"""
IPC Backend — wrapper around kicad-python (kipy) for live KiCad control.

This is the primary control layer for board CRUD, queries, setup, commits,
and selection operations. Requires a running KiCad instance with IPC enabled.

Supports multiple KiCad instances: each instance gets its own IPC socket
(``api.sock`` for the first, ``api-<PID>.sock`` for subsequent ones).
The LLM can discover all running instances and choose which to connect to.

On KiCad 10, the IPC API needs the GUI running. The instance_manager handles
auto-launching and hiding KiCad. On KiCad 11+, headless mode is available.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import tempfile
from typing import Any, Optional

import psutil

from .. import config

logger = logging.getLogger(__name__)

_ipc_client: Optional[Any] = None
_ipc_available_checked: bool = False
_ipc_available: bool = False
#: The socket path of the currently connected instance (None = default)
_active_socket_path: Optional[str] = None


def _check_kipy_available() -> bool:
    """Check if kipy (kicad-python) is importable."""
    global _ipc_available_checked, _ipc_available
    if not _ipc_available_checked:
        try:
            import kipy  # noqa: F401

            _ipc_available = True
        except ImportError:
            _ipc_available = False
        _ipc_available_checked = True
    return _ipc_available


# ---------------------------------------------------------------------------
# Instance discovery
# ---------------------------------------------------------------------------


def _get_ipc_socket_dir() -> str:
    """Get the directory where KiCad creates IPC sockets."""
    if config.IS_WINDOWS:
        # Windows uses named pipes in \\.\pipe\ — but kipy handles this.
        # The socket "path" on Windows is actually a pipe name.
        # KiCad stores socket info in temp dir.
        return tempfile.gettempdir()
    return "/tmp/kicad"


def discover_kicad_instances() -> list[dict[str, Any]]:
    """
    Discover all running KiCad instances with their IPC sockets.

    Each running KiCad creates an IPC socket:
      - First instance: ``api.sock`` (default)
      - Subsequent instances: ``api-<PID>.sock``

    Returns:
        List of instance dicts with pid, socket_path, process_name,
        and whether the IPC is currently reachable.
    """
    instances: list[dict[str, Any]] = []
    seen_pids: set[int] = set()

    # 1. Scan running KiCad processes
    for proc in psutil.process_iter(["pid", "name", "create_time", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "kicad" not in name or "cli" in name:
                continue

            pid = proc.info["pid"]
            if pid in seen_pids:
                continue
            seen_pids.add(pid)

            # Determine this instance's socket path
            socket_path = _guess_socket_for_pid(pid)

            # Get the working directory (shows which project directory is open)
            working_dir = ""
            try:
                working_dir = proc.cwd()
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                pass

            # Parse the command line for project/file path
            cmdline = " ".join(proc.info.get("cmdline") or [])
            cmdline_short = cmdline[:200]

            instances.append({
                "pid": pid,
                "process_name": proc.info.get("name", ""),
                "socket_path": socket_path,
                "is_default": socket_path is not None and socket_path.endswith("api.sock"),
                "create_time": proc.info.get("create_time"),
                "cmdline": cmdline_short,
                "working_directory": working_dir,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # 2. Also scan for orphaned socket files (KiCad crashed but socket remains)
    socket_dir = _get_ipc_socket_dir()
    if os.path.isdir(socket_dir):
        for pattern in ["api.sock", "api-*.sock"]:
            for sock_path in glob.glob(os.path.join(socket_dir, pattern)):
                # Check if this socket corresponds to a running process
                pid_match = re.search(r"api-(\d+)\.sock", sock_path)
                if pid_match:
                    pid = int(pid_match.group(1))
                    if pid in seen_pids:
                        continue  # Already listed via process scan

                instances.append({
                    "pid": pid if pid_match else None,
                    "process_name": "unknown (orphaned socket?)",
                    "socket_path": sock_path,
                    "is_default": sock_path.endswith("api.sock"),
                    "create_time": None,
                    "cmdline": "",
                })

    # 3. Probe each instance for reachability + open documents
    for inst in instances:
        inst["reachable"] = _probe_socket(inst["socket_path"])
        if inst["reachable"]:
            inst["documents"] = _probe_documents(inst["socket_path"])
        else:
            inst["documents"] = []

    return instances


def _guess_socket_for_pid(pid: int) -> Optional[str]:
    """
    Guess the IPC socket path for a given KiCad PID.

    The first KiCad instance uses ``api.sock``; subsequent ones use
    ``api-<PID>.sock``. We check which socket files exist.
    """
    socket_dir = _get_ipc_socket_dir()

    # Check for PID-specific socket first
    pid_socket = os.path.join(socket_dir, f"api-{pid}.sock")
    if os.path.exists(pid_socket):
        return pid_socket

    # On Windows, check named pipe
    if config.IS_WINDOWS:
        pid_pipe = f"\\\\.\\pipe\\kicad-api-{pid}"
        # Can't easily check named pipe existence, but kipy handles it

    # Check for default socket (first instance)
    default_socket = os.path.join(socket_dir, "api.sock")
    if os.path.exists(default_socket):
        return default_socket

    return None


def _probe_socket(socket_path: Optional[str]) -> bool:
    """Quickly check if a socket is reachable (KiCad running and IPC responsive)."""
    if not socket_path or not _check_kipy_available():
        return False
    try:
        import kipy

        client = kipy.KiCad(
            socket_path=socket_path,
            client_name=f"{config.IPC_CLIENT_NAME}-probe",
            timeout_ms=2000,
        )
        client.ping()
        client.close()
        return True
    except Exception:
        return False


def _probe_documents(socket_path: Optional[str]) -> list[dict[str, Any]]:
    """Get the list of open documents from an instance with full paths."""
    if not socket_path or not _check_kipy_available():
        return []
    try:
        import kipy

        client = kipy.KiCad(
            socket_path=socket_path,
            client_name=f"{config.IPC_CLIENT_NAME}-probe",
            timeout_ms=2000,
        )
        docs = client.get_open_documents()
        result = []
        for d in docs:
            # Extract document info — DocumentSpecifier has name and type
            doc_info: dict[str, Any] = {
                "name": str(d),
            }
            # Try to get more details from the document specifier
            try:
                if hasattr(d, "name"):
                    doc_info["name"] = d.name
            except Exception:
                pass
            try:
                if hasattr(d, "type"):
                    from ..lookups import doc_type_name
                    doc_info["type"] = doc_type_name(d.type)
            except Exception:
                pass
            result.append(doc_info)
        client.close()
        return result[:10]  # Cap to avoid huge responses
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Client management
# ---------------------------------------------------------------------------


def get_ipc_client() -> Optional[Any]:
    """
    Get or create the IPC API client.

    Connects to the active socket (set via connect_to_instance) or the
    default socket if none selected.

    Returns None if kipy is not installed or KiCad is not reachable.
    """
    global _ipc_client

    if _ipc_client is not None:
        # Verify the cached connection is still alive. KiCad may have closed the
        # board, restarted, or the socket may have gone away — without this probe
        # we'd keep handing out a dead client (BUG: stale connection caching).
        try:
            _ipc_client.ping()
            return _ipc_client
        except Exception as e:  # noqa: BLE001 — any failure means reconnect
            logger.debug("Cached IPC client lost (%s); reconnecting", e)
            try:
                _ipc_client.close()
            except Exception:
                pass
            _ipc_client = None
            # fall through and attempt a fresh connection

    if not _check_kipy_available():
        logger.debug("kicad-python (kipy) not installed — IPC API unavailable")
        return None

    socket_path = _active_socket_path or config.IPC_SOCKET_PATH

    try:
        import kipy

        # Two-phase connect: probe with a short timeout so an unreachable KiCad
        # fails fast (BUG: previously the full IPC_TIMEOUT_MS — often 60s — was
        # used for the probe, making every IPC op hang for a minute when KiCad
        # wasn't running). On success, cache a client with the full timeout for
        # real (potentially slow) operations.
        probe_timeout = min(config.IPC_TIMEOUT_MS, 5000)
        probe = kipy.KiCad(
            socket_path=socket_path,
            client_name=f"{config.IPC_CLIENT_NAME}-probe",
            kicad_token=config.IPC_TOKEN,
            timeout_ms=probe_timeout,
        )
        probe.ping()  # raises if KiCad is not reachable within probe_timeout

        client = kipy.KiCad(
            socket_path=socket_path,
            client_name=config.IPC_CLIENT_NAME,
            kicad_token=config.IPC_TOKEN,
            timeout_ms=config.IPC_TIMEOUT_MS,
        )
        _ipc_client = client
        logger.info("Connected to KiCad IPC API at %s", socket_path or "default socket")
        return _ipc_client
    except Exception as e:
        logger.debug("Could not connect to KiCad IPC API (%s): %s", socket_path, e)
        return None


def connect_to_instance(socket_path: Optional[str] = None, pid: Optional[int] = None) -> dict[str, Any]:
    """
    Connect to a specific KiCad instance by socket path or PID.

    Args:
        socket_path: The IPC socket path to connect to.
        pid: The KiCad process ID (will derive socket path if socket_path not given).

    Returns:
        {ok, socket_path, message}
    """
    global _active_socket_path, _ipc_client

    # Determine target socket
    if socket_path is None and pid is not None:
        socket_path = _guess_socket_for_pid(pid)
    elif socket_path is None:
        return {
            "ok": False,
            "error": "Provide either socket_path or pid to select an instance",
        }

    # Close existing connection
    reset_ipc_client()

    # Set the active socket
    _active_socket_path = socket_path

    # Try to connect
    client = get_ipc_client()
    if client is not None:
        return {
            "ok": True,
            "socket_path": socket_path,
            "message": f"Connected to KiCad instance at {socket_path}",
        }
    else:
        _active_socket_path = None
        return {
            "ok": False,
            "socket_path": socket_path,
            "error": f"Could not connect to KiCad instance at {socket_path}. "
            "The instance may not have IPC enabled or may be busy.",
        }


def get_active_instance() -> dict[str, Any]:
    """Get info about the currently connected instance."""
    return {
        "socket_path": _active_socket_path or config.IPC_SOCKET_PATH or "default",
        "connected": _ipc_client is not None,
    }


def reset_ipc_client() -> None:
    """Reset the IPC client (forces reconnection on next use)."""
    global _ipc_client
    if _ipc_client is not None:
        try:
            _ipc_client.close()
        except Exception:
            pass
    _ipc_client = None


def is_ipc_available() -> bool:
    """Check if the IPC API is available (kipy installed + KiCad running)."""
    return get_ipc_client() is not None


def get_board() -> Optional[Any]:
    """Get the currently open board from KiCad, or None."""
    client = get_ipc_client()
    if client is None:
        return None
    try:
        return client.get_board()
    except Exception as e:
        logger.debug("Could not get board: %s", e)
        return None


def get_project(doc: Any = None) -> Optional[Any]:
    """Get the project for a document, or None."""
    client = get_ipc_client()
    if client is None:
        return None
    try:
        if doc is None:
            board = client.get_board()
            doc = board.document
        return client.get_project(doc)
    except Exception as e:
        logger.debug("Could not get project: %s", e)
        return None
