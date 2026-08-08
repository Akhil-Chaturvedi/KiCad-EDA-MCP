"""
MCP framework for the KiCad MCP Server.

Provides the @tool decorator, tool registration, JSON-schema generation from
type annotations, router dispatch, and shared utilities.

Framework with additions for:
  - Router tools (operation parameter dispatch)
  - dry_run / force / limit / commit_message safety parameters
  - Mutation gating (global read-only mode)
  - Structured {ok, message, error, data} returns
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import logging
import time
import typing
from typing import Any, Callable, Optional, Sequence

from mcp.server import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.types import (
    GetPromptResult,
    Prompt,
    PromptArgument,
    PromptMessage,
    Resource,
    TextContent,
    Tool as MCPTool,
)

from . import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

MCP_SERVER: Optional[Server] = None
#: Registered tools: name -> metadata dict
_REGISTERED_TOOLS: dict[str, dict[str, Any]] = {}
#: Registered resources: uri -> handler
_REGISTERED_RESOURCES: dict[str, dict[str, Any]] = {}
#: Registered prompts: name -> handler
_REGISTERED_PROMPTS: dict[str, dict[str, Any]] = {}
#: Default tool timeout (seconds).  MCP clients may impose their own
#: shorter timeout (e.g. 60 s in Kilo Code); this value controls the
#: server-side asyncio deadline only.
_TOOL_TIMEOUT: float = 300.0


def get_mcp_server() -> Server:
    """Get or create the global MCP server instance."""
    global MCP_SERVER
    if MCP_SERVER is None:
        MCP_SERVER = Server("kicad-eda-mcp")
    return MCP_SERVER


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------


def ok(data: Any = None, message: str = "OK") -> dict[str, Any]:
    """Build a success result dict."""
    return {"ok": True, "message": message, "error": None, "data": data}


def error(message: str, error_detail: str | None = None, data: Any = None) -> dict[str, Any]:
    """Build an error result dict."""
    return {"ok": False, "message": message, "error": error_detail or message, "data": data}


def mutation_blocked(operation: str) -> dict[str, Any]:
    """Standard response when mutations are globally disabled."""
    return error(
        f"Mutation '{operation}' blocked: server is in read-only mode. "
        f"Set KICAD_MCP_ENABLE_MUTATIONS=1 to enable writes, or use dry_run=true to preview."
    )


# ---------------------------------------------------------------------------
# @tool decorator
# ---------------------------------------------------------------------------


def tool(
    func: Callable | None = None,
    *,
    name: str | None = None,
    timeout: float | None = None,
    unsafe: bool = False,
) -> Callable:
    """
    Register a function as an MCP tool.

    Can be used as @tool or @tool(name="custom_name", timeout=300).

    The function's docstring becomes the tool description, and its type
    annotations generate the JSON input schema automatically.
    """

    def decorator(fn: Callable) -> Callable:
        tool_name = name or fn.__name__
        tool_desc = (fn.__doc__ or "").strip()
        sig = inspect.signature(fn)
        hints = _resolve_type_hints(fn)

        _REGISTERED_TOOLS[tool_name] = {
            "name": tool_name,
            "description": tool_desc,
            "signature": sig,
            "hints": hints,
            "fn": fn,  # placeholder; replaced by wrapper below (BUG-28)
            "unsafe": unsafe or getattr(fn, "_unsafe", False),
            "timeout": timeout or getattr(fn, "_tool_timeout", _TOOL_TIMEOUT),
        }

        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            meta = _REGISTERED_TOOLS[tool_name]
            # Skip unsafe tools if not enabled (future: global unsafe flag)
            # if meta["unsafe"] and not config.UNSAFE_ENABLED: ...
            start = time.perf_counter()
            try:
                if asyncio.iscoroutinefunction(fn):
                    result = await asyncio.wait_for(fn(*args, **kwargs), timeout=meta["timeout"])
                else:
                    result = fn(*args, **kwargs)
                elapsed = int((time.perf_counter() - start) * 1000)
                if isinstance(result, dict) and result.get("ok"):
                    logger.debug("tool %s ok in %dms", tool_name, elapsed)
                elif isinstance(result, dict):
                    logger.warning(
                        "tool %s failed in %dms: %s", tool_name, elapsed, result.get("error")
                    )
                return result
            except asyncio.TimeoutError:
                logger.error("tool %s timed out after %ss", tool_name, meta["timeout"])
                return error(f"Tool '{tool_name}' timed out after {meta['timeout']}s")
            except Exception as e:
                logger.exception("tool %s raised", tool_name)
                return error(f"Tool '{tool_name}' failed: {e}", error_detail=str(e))

        wrapper._tool_name = tool_name  # type: ignore[attr-defined]
        _REGISTERED_TOOLS[tool_name]["fn"] = wrapper
        return wrapper

    if func is not None:
        return decorator(func)
    return decorator


def unsafe(func: Callable) -> Callable:
    """Mark a tool as unsafe (destructive/debugging operations)."""
    func._unsafe = True  # type: ignore[attr-defined]
    return func


def tool_timeout(seconds: float) -> Callable:
    """Set a custom timeout for a tool."""

    def decorator(func: Callable) -> Callable:
        func._tool_timeout = seconds  # type: ignore[attr-defined]
        return func

    return decorator


# ---------------------------------------------------------------------------
# Router decorator (operation-based dispatch)
# ---------------------------------------------------------------------------


def router(
    router_name: str,
    description: str,
    operations: dict[str, str],
    timeout: float | None = None,
) -> Callable:
    """
    Register a router tool that dispatches based on an 'operation' parameter.

    Args:
        router_name: The MCP tool name (e.g. "kicad_board").
        description: Tool description shown to the LLM.
        operations: Mapping of operation name -> operation description.
        timeout: Per-call timeout.

    The decorated function receives (operation, **kwargs) and must dispatch
    to the appropriate handler.
    """

    def decorator(fn: Callable) -> Callable:
        # Build a rich description listing all operations
        ops_list = "\n".join(f"  - `{op}`: {desc}" for op, desc in sorted(operations.items()))
        full_desc = f"{description}\n\nOperations:\n{ops_list}"

        sig = inspect.signature(fn)
        hints = _resolve_type_hints(fn)

        _REGISTERED_TOOLS[router_name] = {
            "name": router_name,
            "description": full_desc,
            "signature": sig,
            "hints": hints,
            "fn": fn,  # placeholder; replaced by wrapper below (BUG-28)
            "unsafe": False,
            "timeout": timeout or _TOOL_TIMEOUT,
            "is_router": True,
            "operations": operations,
        }

        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            meta = _REGISTERED_TOOLS[router_name]
            start = time.perf_counter()
            try:
                if asyncio.iscoroutinefunction(fn):
                    result = await asyncio.wait_for(fn(*args, **kwargs), timeout=meta["timeout"])
                else:
                    result = fn(*args, **kwargs)
                elapsed = int((time.perf_counter() - start) * 1000)
                if isinstance(result, dict) and not result.get("ok"):
                    logger.warning("router %s failed in %dms: %s", router_name, elapsed, result.get("error"))
                return result
            except asyncio.TimeoutError:
                return error(f"Router '{router_name}' timed out after {meta['timeout']}s")
            except Exception as e:
                logger.exception("router %s raised", router_name)
                return error(f"Router '{router_name}' failed: {e}", error_detail=str(e))

        wrapper._tool_name = router_name  # type: ignore[attr-defined]
        _REGISTERED_TOOLS[router_name]["fn"] = wrapper
        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Resource & Prompt registration
# ---------------------------------------------------------------------------


def resource(uri: str, name: str, description: str, mime_type: str = "text/plain") -> Callable:
    """Register a resource handler."""

    def decorator(fn: Callable) -> Callable:
        _REGISTERED_RESOURCES[uri] = {
            "uri": uri,
            "name": name,
            "description": description,
            "mime_type": mime_type,
            "fn": fn,
        }
        return fn

    return decorator


def prompt(name: str, description: str, arguments: list[PromptArgument] | None = None) -> Callable:
    """Register a prompt handler."""

    def decorator(fn: Callable) -> Callable:
        _REGISTERED_PROMPTS[name] = {
            "name": name,
            "description": description,
            "arguments": arguments or [],
            "fn": fn,
        }
        return fn

    return decorator


# ---------------------------------------------------------------------------
# Schema generation
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Type-hint resolution + argument coercion (BUG-01 fix)
# ---------------------------------------------------------------------------


def _resolve_type_hints(fn: Callable) -> dict[str, Any]:
    """Resolve a function's type hints to live type objects.

    With ``from __future__ import annotations`` (PEP 563), ``inspect.signature``
    returns annotations as *strings*. ``typing.get_type_hints`` evaluates them in
    the function's module namespace, yielding real types (float, int, list[str],
    Optional[...], etc.).
    """
    try:
        hints = typing.get_type_hints(fn, include_extras=True)
    except Exception:  # noqa: BLE001 — fall back to no hints on any resolution failure
        return {}
    # Drop the return-type hint; we only care about parameters.
    hints.pop("return", None)
    return hints


def _unwrap_optional(tp: Any) -> Any:
    """Reduce Optional[T] / T | None to T; leave other types unchanged."""
    origin = getattr(tp, "__origin__", None)
    if origin is typing.Union:
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return tp


def _coerce_value(value: Any, target: Any) -> Any:
    """Coerce a single incoming argument to *target* type when sensible.

    MCP clients sometimes send numbers/lists as JSON strings; this makes the
    server robust regardless of how the value arrives.
    """
    if isinstance(value, str):
        tp = _unwrap_optional(target)
        origin = getattr(tp, "__origin__", None)
        try:
            if tp is int and not isinstance(value, bool):
                return int(value)
            if tp is float:
                return float(value)
            if tp is bool:
                return value.strip().lower() in ("1", "true", "yes", "on")
            if tp is list or origin in (list, typing.Sequence) or origin is list:
                return json.loads(value)
            if tp is dict or origin is dict:
                return json.loads(value)
        except (ValueError, TypeError, json.JSONDecodeError):
            return value
    return value


def _coerce_arguments(arguments: dict[str, Any], hints: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of *arguments* with values coerced to their hinted types."""
    if not hints:
        return arguments
    return {k: _coerce_value(v, hints[k]) if k in hints else v for k, v in arguments.items()}


_PY_TO_JSON: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


def _annotation_to_json_type(raw_type: Any) -> str:
    """Convert a Python type annotation to a JSON schema type string."""
    if raw_type is inspect.Parameter.empty:
        return "string"

    # Unwrap Annotated[type, description]
    if getattr(raw_type, "__origin__", None) is typing.Annotated:
        raw_type = typing.get_args(raw_type)[0]

    origin = getattr(raw_type, "__origin__", None)
    if origin is list or origin is Sequence or raw_type is list:
        return "array"
    if origin is dict or raw_type is dict:
        return "object"
    if raw_type is bool:
        return "boolean"
    if raw_type is int:
        return "integer"
    if raw_type is float:
        return "number"
    # Optional / Union — check if None is an option
    if origin is typing.Union:
        args = [a for a in typing.get_args(raw_type) if a is not type(None)]
        if len(args) == 1:
            return _annotation_to_json_type(args[0])
    return "string"


def _get_param_description(param: inspect.Parameter) -> str:
    """Extract description from Annotated metadata or return empty."""
    ann = param.annotation
    if hasattr(ann, "__metadata__"):
        meta = ann.__metadata__
        if meta:
            return str(meta[0])
    return ""


def _build_input_schema(
    sig: inspect.Signature, hints: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a JSON schema dict from a function signature.

    *hints* must be resolved type hints (via :func:`_resolve_type_hints`) so that
    PEP 563 string annotations are correctly mapped to JSON types (BUG-01).
    """
    hints = hints or {}
    properties: dict[str, Any] = {}
    required: list[str] = []

    for pname, param in sig.parameters.items():
        if pname in ("self",):
            continue

        # Prefer resolved hint; fall back to the raw (possibly string) annotation.
        raw_type = hints.get(pname, param.annotation)
        if getattr(raw_type, "__origin__", None) is typing.Annotated:
            raw_type = typing.get_args(raw_type)[0]

        ptype = _annotation_to_json_type(raw_type)
        desc = _get_param_description(param)

        prop: dict[str, Any] = {"type": ptype}
        if desc:
            prop["description"] = desc

        # Add enum for Literal types
        origin = getattr(raw_type, "__origin__", None)
        if origin is typing.Literal:
            prop["enum"] = list(typing.get_args(raw_type))

        properties[pname] = prop

        if param.default is inspect.Parameter.empty:
            required.append(pname)

    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def get_tool_schemas() -> list[MCPTool]:
    """Generate MCP Tool schemas for all registered tools."""
    tools: list[MCPTool] = []
    for tname, meta in _REGISTERED_TOOLS.items():
        input_schema = _build_input_schema(meta["signature"], meta.get("hints"))
        tools.append(
            MCPTool(
                name=tname,
                description=meta["description"],
                inputSchema=input_schema,
            )
        )
    return tools


def get_tool_names() -> list[str]:
    """Return list of registered tool names."""
    return list(_REGISTERED_TOOLS.keys())


def get_tool_metadata(name: str) -> dict[str, Any] | None:
    """Get metadata for a specific tool."""
    return _REGISTERED_TOOLS.get(name)


def get_resource_schemas() -> list[Resource]:
    """Generate MCP Resource schemas."""
    return [
        Resource(
            uri=r["uri"],
            name=r["name"],
            description=r["description"],
            mimeType=r["mime_type"],
        )
        for r in _REGISTERED_RESOURCES.values()
    ]


def get_prompt_schemas() -> list[Prompt]:
    """Generate MCP Prompt schemas."""
    return [
        Prompt(name=p["name"], description=p["description"], arguments=p["arguments"])
        for p in _REGISTERED_PROMPTS.values()
    ]


# ---------------------------------------------------------------------------
# Dispatch helpers
# ---------------------------------------------------------------------------


async def dispatch_tool(name: str, arguments: dict[str, Any]) -> Any:
    """Dispatch a tool call by name with the given arguments."""
    meta = _REGISTERED_TOOLS.get(name)
    if meta is None:
        return error(f"Unknown tool: {name}")
    fn = meta["fn"]
    arguments = _coerce_arguments(arguments, meta.get("hints", {}))

    # Track for bulk nudge
    _dispatch_start = time.perf_counter()
    try:
        from .bulk_nudge import record_call
        record_call(name)
    except Exception:
        pass

    if asyncio.iscoroutinefunction(fn):
        result = await fn(**arguments)
    else:
        result = fn(**arguments)

    # Activity logging
    _elapsed_ms = int((time.perf_counter() - _dispatch_start) * 1000)
    try:
        from .activity_log import log_activity
        op = arguments.get("operation", "")
        success = isinstance(result, dict) and result.get("ok", True)
        err_msg = result.get("error", "") if isinstance(result, dict) else ""
        resp_size = len(str(result)) if result else 0
        log_activity(name, operation=op, duration_ms=_elapsed_ms,
                      success=success, error=err_msg, response_size=resp_size)
    except Exception:
        pass

    # Bulk nudge hint
    try:
        from .bulk_nudge import maybe_add_nudge
        result = maybe_add_nudge(name, result)
    except Exception:
        pass

    return result


async def dispatch_resource(uri: str) -> str:
    """Dispatch a resource read by URI."""
    meta = _REGISTERED_RESOURCES.get(uri)
    if meta is None:
        return f"Unknown resource: {uri}"
    fn = meta["fn"]
    if asyncio.iscoroutinefunction(fn):
        return await fn()
    return fn()


async def dispatch_prompt(name: str, arguments: dict[str, Any]) -> GetPromptResult:
    """Dispatch a prompt by name."""
    meta = _REGISTERED_PROMPTS.get(name)
    if meta is None:
        return GetPromptResult(description=f"Unknown prompt: {name}", messages=[])
    fn = meta["fn"]
    if asyncio.iscoroutinefunction(fn):
        result = await fn(**arguments)
    else:
        result = fn(**arguments)
    if isinstance(result, str):
        return GetPromptResult(
            description=meta["description"],
            messages=[PromptMessage(role="user", content=TextContent(type="text", text=result))],
        )
    return result


# ---------------------------------------------------------------------------
# Mutation guard helper
# ---------------------------------------------------------------------------


def check_mutation_allowed(operation: str, dry_run: bool = False, force: bool = False) -> dict[str, Any] | None:
    """
    Check if a mutation operation is allowed.

    Returns None if allowed, or an error dict if blocked.
    """
    if dry_run:
        return None  # dry_run is always allowed
    if not config.ENABLE_MUTATIONS:
        return mutation_blocked(operation)
    return None
