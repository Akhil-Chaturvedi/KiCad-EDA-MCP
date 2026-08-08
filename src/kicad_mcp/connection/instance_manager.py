"""
KiCad Instance Manager — auto-launch, connect, and manage KiCad processes.

On KiCad 10, the IPC API requires a running GUI instance. This manager:
  1. Detects if KiCad is already running (via IPC ping or process scan)
  2. If not running and AUTO_LAUNCH is enabled, launches kicad.exe as a detached process
  3. Waits for the IPC API to become available
  4. Tracks the process for health monitoring and cleanup

On KiCad 11+, kicad-cli api-server provides headless mode (no window needed).

"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import psutil

from .. import config
from .cli_manager import find_kicad_cli

logger = logging.getLogger(__name__)

# KiCad process names to search for
KICAD_PROCESS_NAMES = ["kicad.exe", "kicad"]


class KiCadInstance:
    """Represents a managed KiCad process instance."""

    def __init__(self, pid: int, process: Optional[subprocess.Popen] = None, auto_launched: bool = False):
        self.pid = pid
        self.process = process
        self.auto_launched = auto_launched
        self.created_at = time.time()
        self.last_active = time.time()

    def is_alive(self) -> bool:
        """Check if the KiCad process is still running."""
        if self.process is not None:
            return self.process.poll() is None
        # Check by PID
        return psutil.pid_exists(self.pid)

    def terminate(self) -> None:
        """Terminate the KiCad process (only if we launched it)."""
        if not self.auto_launched:
            logger.info("Not terminating KiCad PID %d (not auto-launched)", self.pid)
            return

        if self.process is not None:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
                logger.info("Terminated KiCad PID %d", self.pid)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
                logger.info("Killed KiCad PID %d", self.pid)
            except Exception as e:
                logger.warning("Error terminating KiCad PID %d: %s", self.pid, e)
        else:
            # Kill by PID
            try:
                proc = psutil.Process(self.pid)
                proc.terminate()
                proc.wait(timeout=5)
                logger.info("Terminated KiCad PID %d", self.pid)
            except Exception as e:
                logger.warning("Error terminating KiCad PID %d: %s", self.pid, e)

    def get_info(self) -> dict:
        """Get instance info dict."""
        return {
            "pid": self.pid,
            "auto_launched": self.auto_launched,
            "created_at": self.created_at,
            "last_active": self.last_active,
            "alive": self.is_alive(),
        }


class KiCadInstanceManager:
    """Manages KiCad process lifecycle — auto-launch, connect, monitor, cleanup."""

    def __init__(self) -> None:
        self._instance: Optional[KiCadInstance] = None
        self._lock = asyncio.Lock()

    def _find_kicad_binary(self) -> Optional[str]:
        """Find the KiCad GUI binary path."""
        if config.KICAD_BIN_PATH and os.path.isfile(config.KICAD_BIN_PATH):
            return config.KICAD_BIN_PATH

        for path in config.KICAD_BIN_CANDIDATES:
            if os.path.isfile(path):
                return path

        # Try to derive from CLI path
        cli_path = find_kicad_cli()
        if cli_path:
            bin_dir = Path(cli_path).parent
            kicad_exe = bin_dir / ("kicad.exe" if config.IS_WINDOWS else "kicad")
            if kicad_exe.exists():
                return str(kicad_exe)

        return None

    def _find_running_kicad(self) -> Optional[int]:
        """Find a running KiCad process by scanning process list. Returns PID or None."""
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = proc.info.get("name", "").lower()
                if any(kicad_name in name for kicad_name in KICAD_PROCESS_NAMES):
                    # Make sure it's the main kicad process, not kicad-cli
                    if "cli" not in name:
                        return proc.info["pid"]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return None

    def _find_editor_binary(self, project_file: str | None) -> Optional[str]:
        """Select the appropriate KiCad editor binary based on file type.

        When a specific file type is requested, launch the dedicated editor
        (pcbnew for .kicad_pcb, eeschema for .kicad_sch) so that the IPC API
        immediately sees the open document.  For .kicad_pro or no file, fall
        back to the main kicad.exe project manager.
        """
        kicad_bin = self._find_kicad_binary()
        if not kicad_bin or not project_file:
            return kicad_bin

        # Determine which editor to use based on file extension.
        ext = Path(project_file).suffix.lower()
        editor_name = {
            ".kicad_pcb": "pcbnew",
            ".kicad_sch": "eeschema",
        }.get(ext)

        if not editor_name:
            return kicad_bin  # .kicad_pro or unknown → use project manager

        # Derive editor binary from the kicad.exe directory.
        exe_suffix = ".exe" if config.IS_WINDOWS else ""
        editor_exe = Path(kicad_bin).parent / f"{editor_name}{exe_suffix}"
        if editor_exe.exists():
            logger.info("Using %s for %s file", editor_name, ext)
            return str(editor_exe)

        logger.warning("%s not found at %s, falling back to %s", editor_name, editor_exe, kicad_bin)
        return kicad_bin

    def _launch_kicad(self, project_file: str | None = None) -> Optional[KiCadInstance]:
        """
        Launch KiCad as a detached background process.

        When *project_file* is a ``.kicad_pcb`` or ``.kicad_sch``, the
        dedicated editor (pcbnew / eeschema) is launched so that the IPC API
        immediately sees the open document.

        Args:
            project_file: Optional .kicad_pro/.kicad_pcb/.kicad_sch to open.

        Returns:
            KiCadInstance or None if launch failed.
        """
        kicad_bin = self._find_editor_binary(project_file)
        if not kicad_bin:
            logger.error("KiCad binary not found. Set KICAD_BIN_PATH or install KiCad.")
            return None

        cmd = [kicad_bin]
        if project_file:
            cmd.append(project_file)

        try:
            # Launch as detached process (survives parent shutdown)
            if config.IS_WINDOWS:
                # Windows: CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_NO_WINDOW
                creationflags = (
                    subprocess.CREATE_NEW_PROCESS_GROUP
                    | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                )
                process = subprocess.Popen(
                    cmd,
                    creationflags=creationflags,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
            else:
                # Unix: start_new_session creates a new process group
                process = subprocess.Popen(
                    cmd,
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )

            instance = KiCadInstance(
                pid=process.pid,
                process=process,
                auto_launched=True,
            )
            logger.info("Launched KiCad (PID %d): %s", process.pid, " ".join(cmd))
            return instance

        except Exception as e:
            logger.error("Failed to launch KiCad: %s", e)
            return None

    def _wait_for_ipc(self, instance: KiCadInstance, timeout: float = 60.0) -> bool:
        """
        Wait for the IPC API to become available.

        Args:
            instance: The KiCad instance to wait for.
            timeout: Maximum wait time in seconds.

        Returns:
            True if IPC became available, False on timeout.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not instance.is_alive():
                logger.error("KiCad process died before IPC became available")
                return False

            try:
                from ..backends.ipc_backend import get_ipc_client, reset_ipc_client

                reset_ipc_client()
                client = get_ipc_client()
                if client is not None:
                    logger.info("KiCad IPC API available (PID %d)", instance.pid)
                    return True
            except Exception:
                pass

            time.sleep(1.0)

        logger.warning("Timed out waiting for KiCad IPC API after %.0fs", timeout)
        return False

    def _probe_ipc(self) -> bool:
        """Quickly check whether the IPC API currently responds (BUG-27)."""
        try:
            from ..backends.ipc_backend import get_ipc_client, reset_ipc_client

            reset_ipc_client()
            return get_ipc_client() is not None
        except Exception:  # noqa: BLE001
            return False

    async def ensure_kicad_running(self, project_file: str | None = None) -> dict:
        """
        Ensure a KiCad instance is running and IPC is available.

        If KiCad is already running, reuses it. If not, auto-launches (if enabled).
        Hides the window if configured.

        Returns:
            {ok, pid, auto_launched, ipc_available}
        """
        async with self._lock:
            # Check if we already have a tracked instance
            if self._instance and self._instance.is_alive():
                self._instance.last_active = time.time()
                ipc_ok = self._probe_ipc()
                return {
                    "ok": ipc_ok,
                    "pid": self._instance.pid,
                    "auto_launched": self._instance.auto_launched,
                    "ipc_available": ipc_ok,
                    "message": "KiCad already running (tracked)"
                    + (" (IPC ready)" if ipc_ok else " (IPC not responding)"),
                }

            # Check if KiCad is running but not tracked by us
            existing_pid = self._find_running_kicad()
            if existing_pid:
                self._instance = KiCadInstance(pid=existing_pid, auto_launched=False)
                logger.info("Found existing KiCad process (PID %d)", existing_pid)
                self._instance.last_active = time.time()
                ipc_ok = self._probe_ipc()
                return {
                    "ok": True,
                    "pid": existing_pid,
                    "auto_launched": False,
                    "ipc_available": ipc_ok,
                    "message": "Found existing KiCad process"
                    + (" (IPC ready)" if ipc_ok else " (IPC not responding yet)"),
                }

            # Auto-launch if enabled
            if not config.AUTO_LAUNCH_KICAD:
                return {
                    "ok": False,
                    "error": "KiCad is not running and auto-launch is disabled. "
                    "Set KICAD_MCP_AUTO_LAUNCH=1 or start KiCad manually.",
                }

            instance = self._launch_kicad(project_file)
            if instance is None:
                return {"ok": False, "error": "Failed to launch KiCad"}

            self._instance = instance

            # Wait for IPC API
            ipc_ok = self._wait_for_ipc(instance, timeout=config.TIMEOUTS["kicad_launch"])

            return {
                "ok": ipc_ok,
                "pid": instance.pid,
                "auto_launched": True,
                "ipc_available": ipc_ok,
                "message": "KiCad launched" + (" and IPC ready" if ipc_ok else " but IPC not ready"),
            }

    def get_instance(self) -> Optional[KiCadInstance]:
        """Get the current tracked KiCad instance."""
        return self._instance

    async def shutdown(self) -> None:
        """Shut down the managed KiCad instance (only auto-launched ones)."""
        if self._instance:
            self._instance.terminate()
            self._instance = None

    def list_instances(self) -> list[dict]:
        """List all tracked instances."""
        if self._instance:
            return [self._instance.get_info()]
        return []


# ---------------------------------------------------------------------------
# Global instance
# ---------------------------------------------------------------------------

_instance_manager: Optional[KiCadInstanceManager] = None


def get_instance_manager() -> KiCadInstanceManager:
    """Get the global KiCad instance manager."""
    global _instance_manager
    if _instance_manager is None:
        _instance_manager = KiCadInstanceManager()
    return _instance_manager
