"""
kicad_system router — KiCad connection, version, and document management.

Operations: ping, get_version, get_open_documents, run_action,
get_kicad_binary_path, get_plugin_settings_path.
"""

from __future__ import annotations

import logging
from typing import Any

from .. import config
from ..connection.cli_manager import get_kicad_version, is_kicad_cli_available
from ..framework import error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    "ping": "Check if KiCad CLI is available and reachable. No params.",
    "get_version": "Get the installed KiCad version string. No params.",
    "get_open_documents": "List documents open in a running KiCad instance (requires IPC). Params: doc_type (optional).",
    "run_action": "Run a KiCad editor action by name (unstable API). Params: action.",
    "get_kicad_binary_path": "Get the full path to a KiCad binary. Params: binary_name.",
    "get_plugin_settings_path": "Get a writable path for plugin settings. Params: identifier.",
    "get_capabilities": "Report which control layers (CLI/IPC/SWIG) are available on this system. No params.",
    "list_instances": "Discover ALL running KiCad instances with their PIDs, socket paths, and open documents. Use this when multiple KiCad windows are open to choose which one to control. No params.",
    "connect_instance": "Connect to a specific running KiCad instance by PID or socket path. Params: pid or socket_path.",
    "get_active_instance": "Get info about the currently connected KiCad instance (socket path, connection status). No params.",
    "launch_kicad": "Launch KiCad GUI (auto-launches if not running, waits for IPC). Params: project_file (optional .kicad_pro/.kicad_pcb/.kicad_sch to open).",
    "shutdown_kicad": "Shut down an auto-launched KiCad instance (only terminates instances launched by this server). No params.",
}


@router("kicad_system", "KiCad system operations: connection, version, documents, capabilities, multi-instance management.", OPERATIONS)
async def kicad_system(
    operation: str,
    doc_type: int | str | None = None,
    action: str | None = None,
    binary_name: str = "kicad-cli",
    identifier: str = "org.kicad.mcp",
    pid: int | None = None,
    socket_path: str | None = None,
    project_file: str | None = None,
) -> dict[str, Any]:
    """System operations router."""
    if operation == "ping":
        cli_available = is_kicad_cli_available()
        ipc_available = _check_ipc_available()
        return ok(
            {
                "kicad_cli_available": cli_available,
                "ipc_available": ipc_available,
                "reachable": cli_available or ipc_available,
            },
            message="KiCad CLI available" if cli_available else "KiCad CLI not found",
        )

    elif operation == "get_version":
        version = get_kicad_version()
        if version:
            return ok({"version": version, "raw": version})
        return error("Could not get KiCad version. Is KiCad installed?")

    elif operation == "get_open_documents":
        return await _get_open_documents(doc_type)

    elif operation == "run_action":
        if not action:
            return error("run_action requires 'action' parameter")
        return await _run_action(action)

    elif operation == "get_kicad_binary_path":
        return _get_binary_path(binary_name)

    elif operation == "get_plugin_settings_path":
        path = config.KICAD_DOCUMENTS_HOME / identifier.replace(".", "_")
        return ok({"path": str(path)})

    elif operation == "get_capabilities":
        return ok(
            {
                "kicad_cli": is_kicad_cli_available(),
                "ipc_api": _check_ipc_available(),
                "swig_pcbnew": _check_swig_available(),
                "mutations_enabled": config.ENABLE_MUTATIONS,
                "auto_launch": config.AUTO_LAUNCH_KICAD,
                "platform": config.SYSTEM,
            }
        )

    elif operation == "list_instances":
        return _list_instances()

    elif operation == "connect_instance":
        return _connect_instance(pid=pid, socket_path=socket_path)

    elif operation == "get_active_instance":
        return _get_active_instance()

    elif operation == "launch_kicad":
        return await _launch_kicad(project_file)

    elif operation == "shutdown_kicad":
        return await _shutdown_kicad()

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")


async def _launch_kicad(project_file: str | None = None) -> dict[str, Any]:
    """Launch KiCad GUI via the instance manager's auto-launch infrastructure.

    If KiCad is already running, reuses the existing instance.  Otherwise,
    launches ``kicad.exe`` as a detached background process, optionally hides
    the window, and waits for the IPC API to become available.
    """
    try:
        from ..connection.instance_manager import get_instance_manager

        mgr = get_instance_manager()
        result = await mgr.ensure_kicad_running(project_file=project_file)
        if result.get("ok"):
            return ok(result, message=result.get("message", "KiCad launched"))
        return error(
            result.get("error", "Failed to launch KiCad"),
            error_detail=result.get("message"),
            data=result,
        )
    except Exception as e:
        return error(f"Failed to launch KiCad: {e}", error_detail=str(e))


async def _shutdown_kicad() -> dict[str, Any]:
    """Shut down an auto-launched KiCad instance.

    Only terminates instances that were launched by this MCP server.  If KiCad
    was started manually by the user, it will not be terminated.
    """
    try:
        from ..connection.instance_manager import get_instance_manager

        mgr = get_instance_manager()
        instance = mgr.get_instance()
        if instance is None:
            return ok({"message": "No managed KiCad instance to shut down"})
        was_auto = instance.auto_launched
        pid = instance.pid
        await mgr.shutdown()
        return ok({
            "message": f"KiCad (PID {pid}) {'shut down' if was_auto else 'was not auto-launched, not terminated'}",
            "pid": pid,
            "was_auto_launched": was_auto,
        })
    except Exception as e:
        return error(f"Failed to shut down KiCad: {e}", error_detail=str(e))


def _check_ipc_available() -> bool:
    """Check if the IPC API is actually reachable.

    Previously this only verified that ``kipy`` was importable, so ``ipc_api`` was
    reported as available even when no KiCad instance was running (BUG-30). Now it
    also performs a real reachability probe via the IPC backend.
    """
    try:
        import kipy  # noqa: F401
    except ImportError:
        return False
    try:
        from ..backends.ipc_backend import is_ipc_available

        return is_ipc_available()
    except Exception:  # noqa: BLE001 — never let a probe failure crash capabilities
        return False


def _check_swig_available() -> bool:
    """Check if SWIG pcbnew bindings are available."""
    try:
        import pcbnew  # noqa: F401

        return True
    except ImportError:
        return False


async def _get_open_documents(doc_type: int | str | None) -> dict[str, Any]:
    """Get open documents via IPC API.

    Per the IPC API contract (kicad-dev-docs/.../ipc-api/for-kicad-developers),
    ``DocumentType`` is an *optional narrowing filter*: omitting it returns all
    open documents. Previously this defaulted to ``1`` (board), which silently
    hid schematics and every other document type (BUG-34). kipy's binding
    requires a type argument, so when no filter is given we iterate over all
    known document types and aggregate the results, reporting the real
    per-document type read back from each ``DocumentSpecifier``.
    """
    try:
        from ..backends.ipc_backend import get_ipc_client

        client = get_ipc_client()
        if client is None:
            return error("IPC API not available. Is KiCad running with IPC enabled?")
        from ..lookups import DOCTYPE_NAMES, doc_type_name, resolve_doc_type

        documents: list[dict[str, Any]] = []
        seen: set[str] = set()

        if doc_type:
            # Narrowing filter requested — query just that type.
            dt = resolve_doc_type(doc_type)
            type_label = doc_type_name(dt)
            for d in client.get_open_documents(dt):
                documents.append({"name": str(d), "type": type_label})
        else:
            # No filter — aggregate across all known document types so we do
            # not hide schematics/projects/etc. (BUG-34).
            for dt in DOCTYPE_NAMES:
                try:
                    for d in client.get_open_documents(dt):
                        key = str(d)
                        if key in seen:
                            continue
                        seen.add(key)
                        documents.append(
                            {"name": key, "type": doc_type_name(d.type)}
                        )
                except Exception:
                    # A given type may not be handled by the running editor;
                    # skip it and continue with the remaining types.
                    continue

        return ok({"documents": documents, "count": len(documents)})
    except Exception as e:
        return error(f"Failed to get open documents: {e}", error_detail=str(e))


async def _run_action(action: str) -> dict[str, Any]:
    """Run a KiCad action via IPC API."""
    try:
        from ..backends.ipc_backend import get_ipc_client

        client = get_ipc_client()
        if client is None:
            return error("IPC API not available. run_action requires a running KiCad instance.")
        result = client.run_action(action)
        return ok({"result": str(result), "action": action})
    except Exception as e:
        return error(f"Failed to run action: {e}", error_detail=str(e))


def _get_binary_path(binary_name: str) -> dict[str, Any]:
    """Get the path to a KiCad binary.

    All KiCad executables (kicad-cli, kicad, pcbnew, eeschema, etc.) live in
    the same ``bin`` directory.  When the IPC API is unavailable we derive
    any binary's path from the CLI binary location, which is always
    discoverable via :func:`find_kicad_cli`.
    """
    # Normalise: strip a leading "kicad/" namespace if present.
    name = binary_name.removeprefix("kicad/")

    # 1. Try the IPC API (most authoritative when KiCad is running).
    try:
        from ..backends.ipc_backend import get_ipc_client

        client = get_ipc_client()
        if client:
            path = client.get_kicad_binary_path(name)
            return ok({"path": path, "binary": name})
    except Exception:
        pass

    # 2. Fallback: derive from the CLI binary path.
    from ..connection.cli_manager import find_kicad_cli
    from pathlib import Path as _Path

    cli_path = find_kicad_cli()
    if cli_path:
        bin_dir = _Path(cli_path).parent
        # On Windows, ensure the .exe extension is present.
        candidate_name = name if "." in name else name + (".exe" if config.IS_WINDOWS else "")
        candidate = bin_dir / candidate_name
        if candidate.exists():
            return ok({"path": str(candidate), "binary": name})

    # 3. Last resort: check the static candidate list from config.
    from .. import config as _cfg

    for pattern_attr in ("KICAD_BIN_CANDIDATES",):
        candidates = getattr(_cfg, pattern_attr, [])
        for c in candidates:
            if c.endswith(name) or c.endswith(name + ".exe"):
                if _Path(c).exists():
                    return ok({"path": c, "binary": name})

    return error(f"Could not find binary: {name}")


def _list_instances() -> dict[str, Any]:
    """Discover all running KiCad instances."""
    try:
        from ..backends.ipc_backend import discover_kicad_instances

        instances = discover_kicad_instances()
        return ok({
            "instances": instances,
            "count": len(instances),
            "hint": "Use connect_instance with pid or socket_path to select one." if len(instances) > 1 else None,
        })
    except Exception as e:
        return error(f"Failed to discover instances: {e}", error_detail=str(e))


def _connect_instance(pid: int | None = None, socket_path: str | None = None) -> dict[str, Any]:
    """Connect to a specific KiCad instance."""
    if pid is None and socket_path is None:
        return error("connect_instance requires either pid or socket_path parameter")

    try:
        from ..backends.ipc_backend import connect_to_instance

        result = connect_to_instance(socket_path=socket_path, pid=pid)
        return result
    except Exception as e:
        return error(f"Failed to connect: {e}", error_detail=str(e))


def _get_active_instance() -> dict[str, Any]:
    """Get info about the currently connected instance."""
    try:
        from ..backends.ipc_backend import get_active_instance

        info = get_active_instance()
        return ok(info)
    except Exception as e:
        return error(f"Failed: {e}", error_detail=str(e))
