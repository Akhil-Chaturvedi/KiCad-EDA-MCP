"""
Central configuration for the KiCad MCP Server.

All tunable constants, timeouts, paths, and feature flags live here.
Environment variables override defaults where noted.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path

# ---------------------------------------------------------------------------
# Mutation safety (from KiPilot pattern)
# ---------------------------------------------------------------------------

#: When False, the entire server is read-only — no board/schematic writes.
#: Override with KICAD_MCP_ENABLE_MUTATIONS=1
ENABLE_MUTATIONS: bool = os.environ.get("KICAD_MCP_ENABLE_MUTATIONS", "0") == "1"

#: When True, dry_run defaults to True for all mutation tools unless explicitly overridden.
DRY_RUN_DEFAULT: bool = os.environ.get("KICAD_MCP_DRY_RUN_DEFAULT", "1") == "1"

# ---------------------------------------------------------------------------
# IPC API connection
# ---------------------------------------------------------------------------

#: Override the IPC socket path. Leave None to auto-detect (KICAD_API_SOCKET env or default).
IPC_SOCKET_PATH: str | None = os.environ.get("KICAD_API_SOCKET")

#: Override the IPC token. Leave None to auto-detect (KICAD_API_TOKEN env).
IPC_TOKEN: str | None = os.environ.get("KICAD_API_TOKEN")

#: Client name reported to KiCad for identification.
IPC_CLIENT_NAME: str = os.environ.get("KICAD_MCP_CLIENT_NAME", "kicad-eda-mcp")

#: Timeout for IPC API requests in milliseconds.
IPC_TIMEOUT_MS: int = int(os.environ.get("KICAD_MCP_IPC_TIMEOUT_MS", "60000"))

#: Max retries when connecting to the IPC socket.
IPC_CONNECT_RETRIES: int = int(os.environ.get("KICAD_MCP_IPC_CONNECT_RETRIES", "10"))

#: Delay between IPC connect retries (seconds).
IPC_CONNECT_DELAY: float = float(os.environ.get("KICAD_MCP_IPC_CONNECT_DELAY", "0.5"))

# ---------------------------------------------------------------------------
# KiCad process management
# ---------------------------------------------------------------------------

#: When True, auto-launch KiCad if no running instance is detected.
AUTO_LAUNCH_KICAD: bool = os.environ.get("KICAD_MCP_AUTO_LAUNCH", "1") == "1"

#: Idle time-to-live in seconds before auto-launched KiCad is shut down (0 = never).
KICAD_IDLE_TTL: float = float(os.environ.get("KICAD_MCP_IDLE_TTL", "1800"))

#: Health-check interval for the supervisor (seconds).
SUPERVISOR_INTERVAL: float = float(os.environ.get("KICAD_MCP_SUPERVISOR_INTERVAL", "60"))

#: Override the KiCad executable path (e.g. kicad.exe or kicad-cli).
KICAD_BIN_PATH: str | None = os.environ.get("KICAD_BIN_PATH")

#: Override the kicad-cli path specifically.
KICAD_CLI_PATH: str | None = os.environ.get("KICAD_CLI_PATH")

#: Override the KiCad bundled Python path (for SWIG pcbnew).
KICAD_PYTHON_PATH: str | None = os.environ.get("KICAD_PYTHON_PATH")

# ---------------------------------------------------------------------------
# Timeouts
# ---------------------------------------------------------------------------

TIMEOUTS = {
    "kicad_cli_version_check": 15.0,
    "kicad_cli_export": 300.0,
    "kicad_cli_drc": 600.0,
    "kicad_cli_erc": 300.0,
    "kicad_cli_import": 120.0,
    "kicad_cli_upgrade": 60.0,
    "pcbnew_script": 120.0,
    "ipc_request": IPC_TIMEOUT_MS / 1000.0,
    "kicad_launch": 60.0,
}

#: CLI validation retry attempts (handles cold-start transient failures).
CLI_VALIDATE_ATTEMPTS: int = 3
CLI_VALIDATE_BACKOFF: float = 0.5

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOG_LEVEL: str = os.environ.get("KICAD_MCP_LOG_LEVEL", "INFO")
LOG_FILE: str | None = os.environ.get("KICAD_MCP_LOG_FILE")

# ---------------------------------------------------------------------------
# HTTP transport
# ---------------------------------------------------------------------------

HTTP_HOST: str = os.environ.get("KICAD_MCP_HTTP_HOST", "127.0.0.1")
HTTP_PORT: int = int(os.environ.get("KICAD_MCP_HTTP_PORT", "8765"))

# ---------------------------------------------------------------------------
# Defaults for tools
# ---------------------------------------------------------------------------

#: Default limit for list/query operations (prevents context-window blowup).
DEFAULT_LIMIT: int = 200

#: Commit message prefix for mutation operations.
COMMIT_MESSAGE_PREFIX: str = os.environ.get("KICAD_MCP_COMMIT_PREFIX", "KiCad MCP")

# ---------------------------------------------------------------------------
# Platform detection
# ---------------------------------------------------------------------------

SYSTEM: str = platform.system()
IS_WINDOWS: bool = SYSTEM == "Windows"
IS_MACOS: bool = SYSTEM == "Darwin"
IS_LINUX: bool = SYSTEM == "Linux"

# ---------------------------------------------------------------------------
# KiCad installation paths (platform-specific common locations)
# ---------------------------------------------------------------------------

def _versioned_bin_dirs() -> list[str]:
    """Discover KiCad install roots that use a version subdirectory.

    KiCad 9+ on Windows installs into ``C:\\Program Files\\KiCad\\<version>\\bin``
    (e.g. ``...\\KiCad\\10.0\\bin``). The static candidate lists below miss this,
    so we glob for it. BUG-24.
    """
    dirs: list[str] = []
    if IS_WINDOWS:
        import glob as _glob

        for base in (r"C:\Program Files\KiCad", r"C:\Program Files (x86)\KiCad", r"C:\KiCad"):
            dirs.extend(sorted(_glob.glob(base + r"\*\bin"), reverse=True))
    return dirs


def _kicad_bin_candidates() -> list[str]:
    """Return candidate paths for the KiCad binary (kicad.exe / kicad)."""
    if IS_WINDOWS:
        return [
            r"C:\Program Files\KiCad\bin\kicad.exe",
            r"C:\Program Files (x86)\KiCad\bin\kicad.exe",
            r"C:\KiCad\bin\kicad.exe",
        ] + [d + r"\kicad.exe" for d in _versioned_bin_dirs()]
    if IS_MACOS:
        return [
            "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad",
            "/Applications/kicad/KiCad.app/Contents/MacOS/kicad",
        ]
    return [
        "/usr/bin/kicad",
        "/usr/local/bin/kicad",
        "/opt/kicad/bin/kicad",
        "/snap/kicad/current/usr/bin/kicad",
    ]


def _kicad_cli_candidates() -> list[str]:
    """Return candidate paths for the kicad-cli binary."""
    if IS_WINDOWS:
        return [
            r"C:\Program Files\KiCad\bin\kicad-cli.exe",
            r"C:\Program Files (x86)\KiCad\bin\kicad-cli.exe",
            r"C:\KiCad\bin\kicad-cli.exe",
        ] + [d + r"\kicad-cli.exe" for d in _versioned_bin_dirs()]
    if IS_MACOS:
        return [
            "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
            "/Applications/kicad/KiCad.app/Contents/MacOS/kicad-cli",
        ]
    return [
        "/usr/bin/kicad-cli",
        "/usr/local/bin/kicad-cli",
        "/opt/kicad/bin/kicad-cli",
        "/snap/kicad/current/usr/bin/kicad-cli",
    ]


def _kicad_python_candidates() -> list[str]:
    """Return candidate paths for KiCad's bundled Python (for SWIG pcbnew)."""
    if IS_WINDOWS:
        return [r"C:\Program Files\KiCad\bin\python.exe"] + [
            d + r"\python.exe" for d in _versioned_bin_dirs()
        ]
    if IS_MACOS:
        return ["/Applications/KiCad/KiCad.app/Contents/Frameworks/python3"]
    return ["/usr/bin/python3"]


KICAD_BIN_CANDIDATES: list[str] = _kicad_bin_candidates()
KICAD_CLI_CANDIDATES: list[str] = _kicad_cli_candidates()
KICAD_PYTHON_CANDIDATES: list[str] = _kicad_python_candidates()

# ---------------------------------------------------------------------------
# KiCad user data directories
# ---------------------------------------------------------------------------


def _latest_version_subdir(base: Path) -> Path:
    """Return the highest version-numbered subdirectory of *base*, or *base* itself.

    KiCad 9+ creates a version subdirectory (e.g. ``10.0``, ``9.0``) inside
    both the configuration and documents base directories.  See the official
    docs: *kicad.adoc §config-file-location* and *§Advanced environment
    variables* — ``KICAD_CONFIG_HOME`` / ``KICAD_DOCUMENTS_HOME`` are **base**
    paths and "subdirectories will be created within this directory for each
    KiCad minor version".
    """
    if base.is_dir():
        version_dirs = sorted(
            (d for d in base.iterdir() if d.is_dir() and d.name[:1].isdigit()),
            key=lambda d: d.name,
            reverse=True,
        )
        if version_dirs:
            return version_dirs[0]
    return base


def _kicad_documents_home() -> Path:
    """Return the KiCad user-documents directory (versioned).

    Per the official docs, ``KICAD_DOCUMENTS_HOME`` is a **base** path and
    version subdirectories are created within it for each KiCad minor version.
    """
    if IS_WINDOWS or IS_MACOS:
        default_base = Path.home() / "Documents" / "KiCad"
    else:
        default_base = Path.home() / ".local" / "share" / "KiCad"

    base = Path(os.environ.get("KICAD_DOCUMENTS_HOME", str(default_base)))
    return _latest_version_subdir(base)


def _kicad_config_home() -> Path:
    """Return the KiCad configuration directory (versioned).

    Per the official docs (*kicad.adoc §config-file-location*), KiCad 9+
    stores all configuration (sym-lib-table, fp-lib-table, kicad_common.json,
    etc.) inside a **version subdirectory** such as ``kicad/10.0``. The
    ``KICAD_CONFIG_HOME`` environment variable, if set, replaces the
    platform-specific base directory, but version subdirectories are still
    created within it.
    """
    if IS_WINDOWS:
        default_base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "kicad"
    elif IS_MACOS:
        default_base = Path.home() / "Library" / "Preferences" / "kicad"
    else:
        default_base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "kicad"

    base = Path(os.environ.get("KICAD_CONFIG_HOME", str(default_base)))
    return _latest_version_subdir(base)


KICAD_DOCUMENTS_HOME: Path = _kicad_documents_home()
KICAD_CONFIG_HOME: Path = _kicad_config_home()
