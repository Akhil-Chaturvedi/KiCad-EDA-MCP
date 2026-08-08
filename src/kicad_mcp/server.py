"""
MCP Server setup and wiring for the KiCad MCP Server.

Registers all tool routers, resources, and prompts with the MCP server,
and provides the transport runners (stdio + HTTP/SSE).
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server

from . import config
from .framework import (
    _REGISTERED_PROMPTS,
    _REGISTERED_RESOURCES,
    _REGISTERED_TOOLS,
    dispatch_prompt,
    dispatch_resource,
    dispatch_tool,
    get_prompt_schemas,
    get_resource_schemas,
    get_tool_schemas,
)

logger = logging.getLogger(__name__)
_LOGGING_CONFIGURED = False
#: Tool mode requested via CLI (set before create_server)
_tool_mode_requested: str = "router"


def _configure_logging() -> None:
    """Configure logging to stderr (keeps stdout clean for MCP traffic)."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED:
        return

    level = getattr(logging, config.LOG_LEVEL.upper(), logging.INFO)
    pkg_logger = logging.getLogger("kicad_mcp")
    pkg_logger.handlers.clear()
    pkg_logger.setLevel(level)
    pkg_logger.propagate = False

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(formatter)
    pkg_logger.addHandler(stderr_handler)

    if config.LOG_FILE:
        from pathlib import Path

        log_path = Path(config.LOG_FILE)
        if str(log_path.parent) not in {"", "."}:
            log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        pkg_logger.addHandler(file_handler)

    _LOGGING_CONFIGURED = True


def _import_all_tools() -> None:
    """Import all tool modules to trigger @router/@tool registration."""
    import importlib

    # Import resources and prompts first
    try:
        importlib.import_module(".resources_prompts", package=__package__)
    except Exception as e:
        logger.warning("Failed to import resources_prompts: %s", e)

    # Import order matters — foundational tools first
    try:
        importlib.import_module(".tools.calculator", package=__package__)  # pure math, no deps
    except Exception as e:
        logger.warning("Failed to import calculator tools: %s", e)

    # These imports will be added as each router is implemented:
    for mod_name in [
        "system",
        "project",
        "board",
        "board_export",
        "board_check",
        "schematic",
        "schematic_edit",
        "footprint",
        "symbol",
        "gerber",
        "jobset",
        "library",
        "swig",
        "analysis",
        "codegen",
        "workflow",
        "worksheet",
        "routing",
        "quality_gates",
        "analysis_tools",
        "placement",
    ]:
        try:
            importlib.import_module(f".tools.{mod_name}", package=__package__)
        except ImportError as e:
            # All tool modules listed above are implemented, so an ImportError
            # almost always indicates a real bug (e.g. a typo in an import, a
            # missing dependency) rather than an unimplemented module. Log it
            # loudly instead of swallowing it silently (BUG-33). We still skip
            # the module so the server can start with the remaining tools.
            logger.warning(
                "Failed to import tools.%s (ImportError): %s — "
                "this usually indicates a real bug, not an unimplemented module",
                mod_name,
                e,
            )
        except Exception as e:
            logger.warning("Failed to import tools.%s: %s", mod_name, e)

    # Register meta-tools for dynamic mode (if enabled)
    if _tool_mode_requested == "dynamic":
        try:
            from .tool_registry import register_meta_tools, set_tool_mode

            register_meta_tools()
            set_tool_mode("dynamic")
            logger.info("Tool mode: dynamic (progressive disclosure — %d visible tools)", 3)
        except Exception as e:
            logger.warning("Failed to set up dynamic tool mode: %s", e)
    else:
        from .tool_registry import register_meta_tools, set_tool_mode

        # Always register meta-tools (profiles, search, capabilities)
        # even in router mode so the LLM can use them
        register_meta_tools()
        set_tool_mode("router")
        logger.info("Tool mode: router (all %d routers visible)", len(_REGISTERED_TOOLS))


def create_server() -> Server:
    """Create and configure the MCP server with all handlers."""
    _configure_logging()
    _import_all_tools()

    server = Server("kicad-eda-mcp")

    @server.list_tools()
    async def handle_list_tools() -> list:
        # In dynamic mode, only show visible tools (progressive disclosure)
        try:
            from .tool_registry import get_visible_tools

            visible = get_visible_tools()
            all_schemas = get_tool_schemas()
            return [t for t in all_schemas if t.name in visible]
        except ImportError:
            return get_tool_schemas()

    @server.call_tool()
    async def handle_call_tool(name: str, arguments: dict[str, Any] | None) -> list:
        result = await dispatch_tool(name, arguments or {})
        from mcp.types import TextContent
        import json

        # Format result as text content
        if isinstance(result, dict):
            text = json.dumps(result, indent=2, default=str)
        else:
            text = str(result)
        return [TextContent(type="text", text=text)]

    @server.list_resources()
    async def handle_list_resources() -> list:
        return get_resource_schemas()

    @server.read_resource()
    async def handle_read_resource(uri: str) -> str:
        return await dispatch_resource(uri)

    @server.list_prompts()
    async def handle_list_prompts() -> list:
        return get_prompt_schemas()

    @server.get_prompt()
    async def handle_get_prompt(name: str, arguments: dict[str, Any] | None) -> Any:
        return await dispatch_prompt(name, arguments or {})

    logger.info(
        "KiCad MCP Server ready: %d tools, %d resources, %d prompts. Mutations: %s",
        len(_REGISTERED_TOOLS),
        len(_REGISTERED_RESOURCES),
        len(_REGISTERED_PROMPTS),
        "ENABLED" if config.ENABLE_MUTATIONS else "DISABLED (read-only)",
    )

    return server


async def run_stdio() -> None:
    """Run the MCP server over stdio transport."""
    server = create_server()
    init_options = InitializationOptions(
        server_name="kicad-eda-mcp",
        server_version="0.1.0",
        capabilities=server.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, init_options)


async def run_http(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Run the MCP server over HTTP/SSE transport."""
    # Use the MCP SDK's SSE server if available
    try:
        from mcp.server.sse import SseServerTransport
        from starlette.applications import Starlette
        from starlette.routing import Mount, Route
        from starlette.responses import JSONResponse
        import uvicorn

        server = create_server()
        sse = SseServerTransport("/messages/")

        async def handle_sse(request):
            async with sse.connect_sse(request.scope, request.receive, request._send) as streams:
                init_options = InitializationOptions(
                    server_name="kicad-eda-mcp",
                    server_version="0.1.0",
                    capabilities=server.get_capabilities(
                        notification_options=NotificationOptions(),
                        experimental_capabilities={},
                    ),
                )
                await server.run(streams[0], streams[1], init_options)

        app = Starlette(
            routes=[
                Route("/sse", endpoint=handle_sse),
                Mount("/messages/", app=sse.handle_post_message),
            ]
        )

        logger.info("Starting KiCad MCP Server on http://%s:%d/sse", host, port)
        config_obj = uvicorn.Config(app, host=host, port=port, log_level="warning")
        uv_server = uvicorn.Server(config_obj)
        await uv_server.serve()

    except ImportError:
        logger.error(
            "HTTP/SSE transport requires additional packages. "
            "Install with: pip install 'mcp[sse]' uvicorn starlette"
        )
        sys.exit(1)
