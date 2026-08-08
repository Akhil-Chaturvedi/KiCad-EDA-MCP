"""Freerouting API server lifecycle management.

Starts and stops Freerouting as a local headless REST API server.
This enables async/non-blocking routing: the server runs in the
background, and the AI interacts with it via individual HTTP calls
(each completing in <1 second), avoiding the 60-second MCP timeout.

The server is started with::

    java -jar freerouting.jar \\
        --gui.enabled=false \\
        --api_server.enabled=true \\
        --api_server.authentication.enabled=false \\
        --api_server-endpoints=http://127.0.0.1:37864

Adapted from the KiCad plugin's ``router_json_api.py`` server management
(https://github.com/freerouting/freerouting, GPLv3).
"""

from __future__ import annotations

import atexit
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .freerouting_runner import check_java, ensure_freerouting_jar
from .api_client import FreeroutingApiClient

logger = logging.getLogger(__name__)

# Default API server settings.
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 37864
STARTUP_TIMEOUT = 30  # seconds to wait for server to become ready

# Track the running server process for cleanup.
_running_process: Optional[subprocess.Popen] = None


def _get_java_major_version(java_path: str) -> int:
    """Get the major Java version from the given java executable.

    Returns:
        Major version number (e.g. 17, 21, 25).  Returns 0 on error.
    """
    import subprocess
    import re

    try:
        result = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        # Java prints version to stderr.
        output = result.stderr or result.stdout
        # Match patterns like "openjdk version "17.0.16"" or "version "21.0.5""
        match = re.search(r'version "(\d+)', output)
        if match:
            return int(match.group(1))
    except Exception:
        pass
    return 0


def _default_user_data_path() -> Path:
    """Get the default data directory for Freerouting."""
    import tempfile

    return Path(tempfile.gettempdir()) / "freerouting" / "mcp"


def start_server(
    jar_path: Optional[str] = None,
    java_path: Optional[str] = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    authentication: bool = False,
    user_data_path: Optional[str] = None,
    extra_args: Optional[list] = None,
) -> Dict[str, Any]:
    """Start Freerouting as a local headless API server.

    The server runs in the background.  Use :func:`stop_server` to shut it
    down, or :func:`get_server_status` to check if it's running.

    Args:
        jar_path: Path to the Freerouting JAR (auto-detected if ``None``).
        java_path: Path to the Java executable (auto-detected if ``None``).
        host: Bind address (default ``127.0.0.1`` for localhost only).
        port: Port number (default ``37864``).
        authentication: If ``True``, require API key authentication.
        user_data_path: Directory for logs and job data.
        extra_args: Additional CLI arguments to pass to Freerouting.

    Returns:
        Dict with ``pid``, ``host``, ``port``, ``base_url``, ``status``.

    Raises:
        RuntimeError: If the server fails to start or Java is not found.
    """
    global _running_process

    # Check if already running.
    if _running_process is not None and _running_process.poll() is None:
        # Verify it's still responding.
        client = FreeroutingApiClient(
            base_url=f"http://{host}:{port}"
        )
        if client.health_check():
            return {
                "pid": _running_process.pid,
                "host": host,
                "port": port,
                "base_url": f"http://{host}:{port}",
                "status": "already_running",
                "message": "Server is already running",
            }
        else:
            # Process exists but not responding — kill and restart.
            try:
                _running_process.terminate()
                _running_process.wait(timeout=5)
            except Exception:
                pass
            _running_process = None

    # Find Java 21+ for the API server.
    # The API server feature requires Freerouting v2.x which needs Java 21+.
    from .java_utils import ensure_java_for_api_server, find_java_for_api_server

    java = java_path or find_java_for_api_server()
    if not java:
        raise RuntimeError(
            "Java 21+ not found. The Freerouting API server requires Java 21+ "
            "(Freerouting v2.x). Options:\n"
            "1. Install Java 21+ from https://adoptium.net/\n"
            "2. Use the 'download_java_for_routing' operation to auto-download\n"
            "3. Use the CLI pipeline (export_dsn → run_freerouting → import_ses) "
            "which works with Java 17."
        )

    # Find or download JAR.
    # Note: API server requires Freerouting v2.x. The clone-on-demand JAR
    # (v1.9.0) only supports CLI mode. For the API server, download v2.x
    # manually from https://github.com/freerouting/freerouting/releases
    jar = jar_path or str(ensure_freerouting_jar())
    if not jar or not os.path.exists(jar):
        raise RuntimeError(
            f"Freerouting JAR not found at {jar}. "
            f"Download freerouting v2.x JAR from "
            f"https://github.com/freerouting/freerouting/releases "
            f"(requires Java 21+)"
        )

    # Build command.
    endpoint = f"http://{host}:{port}"
    data_dir = user_data_path or str(_default_user_data_path())
    Path(data_dir).mkdir(parents=True, exist_ok=True)

    cmd = [
        java,
        "-jar",
        jar,
        "--gui.enabled=false",
        "--api_server.enabled=true",
        f"--api_server.authentication.enabled={'true' if authentication else 'false'}",
        f"--api_server-endpoints={endpoint}",
        f"--user_data_path={data_dir}",
    ]

    if extra_args:
        cmd.extend(extra_args)

    logger.info(f"Starting Freerouting API server: {' '.join(cmd)}")

    # Start the server process.
    try:
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
        }
        if sys.platform == "win32":
            # Hide console window on Windows.
            kwargs["creationflags"] = (
                subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
            )

        _running_process = subprocess.Popen(cmd, **kwargs)
    except Exception as e:
        raise RuntimeError(f"Failed to start Freerouting API server: {e}") from e

    # Register cleanup on exit.
    atexit.register(stop_server)

    # Wait for server to become ready.
    client = FreeroutingApiClient(base_url=f"http://{host}:{port}")
    for attempt in range(STARTUP_TIMEOUT):
        time.sleep(1)

        # Check if process died.
        if _running_process.poll() is not None:
            # Read any output for debugging.
            output = ""
            if _running_process.stdout:
                try:
                    output = _running_process.stdout.read().decode(
                        "utf-8", errors="replace"
                    )
                except Exception:
                    pass
            _running_process = None
            raise RuntimeError(
                f"Freerouting API server exited prematurely "
                f"(exit code {_running_process.returncode if _running_process else 'N/A'})."
                f"\nOutput:\n{output[:2000]}"
            )

        if client.health_check():
            logger.info(
                f"Freerouting API server ready at http://{host}:{port} "
                f"(PID {_running_process.pid})"
            )
            return {
                "pid": _running_process.pid,
                "host": host,
                "port": port,
                "base_url": f"http://{host}:{port}",
                "status": "started",
                "message": "Server started successfully",
            }

    # Timeout waiting for server.
    if _running_process:
        _running_process.terminate()
        _running_process = None

    raise RuntimeError(
        f"Freerouting API server did not become ready within {STARTUP_TIMEOUT}s"
    )


def stop_server() -> Dict[str, Any]:
    """Stop the running Freerouting API server.

    Returns:
        Dict with ``status`` indicating the result.
    """
    global _running_process

    if _running_process is None:
        return {"status": "not_running", "message": "No server process tracked"}

    pid = _running_process.pid
    try:
        _running_process.terminate()
        try:
            _running_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _running_process.kill()
            _running_process.wait(timeout=5)
        logger.info(f"Freerouting API server stopped (PID {pid})")
        _running_process = None
        return {"status": "stopped", "pid": pid}
    except Exception as e:
        logger.error(f"Error stopping server: {e}")
        _running_process = None
        return {"status": "error", "pid": pid, "error": str(e)}


def get_server_status(
    host: str = DEFAULT_HOST, port: int = DEFAULT_PORT
) -> Dict[str, Any]:
    """Check if the Freerouting API server is running and healthy.

    Args:
        host: Server host.
        port: Server port.

    Returns:
        Dict with ``running``, ``status``, and system info if available.
    """
    global _running_process

    client = FreeroutingApiClient(base_url=f"http://{host}:{port}")

    # Check if our tracked process is alive.
    process_alive = (
        _running_process is not None and _running_process.poll() is None
    )

    # Check if server responds.
    try:
        status = client.get_system_status()
        return {
            "running": True,
            "process_tracked": process_alive,
            "pid": _running_process.pid if process_alive else None,
            "host": host,
            "port": port,
            "base_url": f"http://{host}:{port}",
            "system_status": status,
        }
    except Exception:
        return {
            "running": False,
            "process_tracked": process_alive,
            "pid": _running_process.pid if process_alive else None,
            "host": host,
            "port": port,
            "base_url": f"http://{host}:{port}",
            "message": "Server is not responding",
        }


def get_server_logs(max_lines: int = 100) -> Dict[str, Any]:
    """Get recent stdout/stderr output from the running server.

    Args:
        max_lines: Maximum number of lines to return.

    Returns:
        Dict with ``logs`` (list of lines) and ``pid``.
    """
    global _running_process

    if _running_process is None:
        return {"logs": [], "message": "No server process tracked"}

    logs: list[str] = []
    if _running_process.stdout:
        try:
            # Read available output without blocking.
            import select

            while True:
                if sys.platform == "win32":
                    # select() doesn't work on Windows pipes.
                    # Just read what's available.
                    line = _running_process.stdout.readline()
                    if not line:
                        break
                    logs.append(line.decode("utf-8", errors="replace").rstrip())
                    if len(logs) >= max_lines:
                        break
                else:
                    readable, _, _ = select.select(
                        [_running_process.stdout], [], [], 0.1
                    )
                    if not readable:
                        break
                    line = _running_process.stdout.readline()
                    if not line:
                        break
                    logs.append(line.decode("utf-8", errors="replace").rstrip())
                    if len(logs) >= max_lines:
                        break
        except Exception as e:
            logs.append(f"[Error reading logs: {e}]")

    return {"logs": logs, "pid": _running_process.pid}
