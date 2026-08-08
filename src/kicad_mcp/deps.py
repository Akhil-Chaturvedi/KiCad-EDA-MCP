"""
Dependency management — clone-on-demand with preemptive background download.

This module provides:
  - ``ensure_dependency()``: Generic pip installer with verification
  - ``ensure_kicad_sch_api()`` / ``ensure_kipy()`` / ``ensure_cadquery()``: Specific wrappers
  - ``preload_for_toolset()``: Background asyncio task launcher
  - ``TOOLSET_DEPS``: Maps toolset names to required packages

**Preemptive download strategy:**

When the LLM loads a toolset via ``kicad_load_toolset("schematic_edit")``,
it sees the list of operations in that toolset.  At that point we start
downloading the required dependency in the background.  By the time the LLM
actually calls a specific operation, the dependency should already be installed.

We do NOT download all dependencies when ``kicad_discover`` is called — only
when a specific toolset is loaded, so we only download what's actually needed.

Pattern adapted from the existing ``ensure_cadquery()`` in
``backends/library_utils_manager.py``.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import subprocess
import sys
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dependency map: toolset name → list of (pip_name, import_name)
# ---------------------------------------------------------------------------

TOOLSET_DEPS: dict[str, list[tuple[str, str]]] = {
    "system": [],            # No external deps (uses kicad-cli)
    "board": [               # IPC board editing
        ("kicad-python", "kipy"),
    ],
    "exports": [],           # No external deps (uses kicad-cli)
    "schematic": [],         # No external deps (uses kicad-cli)
    "schematic_edit": [      # Pure-Python schematic editing
        ("kicad-sch-api", "kicad_sch_api"),
    ],
    "libraries": [           # Library tools (STEP diff needs cadquery)
        ("cadquery", "cadquery"),
    ],
    "analysis": [],          # No external deps
    "calculators": [],       # No external deps (pure math)
    "legacy": [],            # SWIG pcbnew (bundled with KiCad, not pip)
    "workflow": [],          # No external deps
    "routing": [],           # Freerouting JAR handled separately (not pip)
}

# Track which packages are already installed / being installed
_installed_cache: set[str] = set()
_pending_tasks: dict[str, asyncio.Task] = {}


# ---------------------------------------------------------------------------
# Core: ensure_dependency()
# ---------------------------------------------------------------------------


def _is_importable(import_name: str) -> bool:
    """Check if a module is importable without actually importing it into globals."""
    try:
        importlib.import_module(import_name)
        return True
    except ImportError:
        return False


def ensure_dependency(pip_name: str, import_name: str, timeout: int = 300) -> bool:
    """Ensure a Python package is installed.

    Checks if the package is importable.  If not, runs ``pip install`` in a
    subprocess and verifies the import succeeds afterwards.

    Args:
        pip_name: The pip package name (e.g. ``"kicad-sch-api"``).
        import_name: The Python import name (e.g. ``"kicad_sch_api"``).
        timeout: Maximum seconds to wait for pip install.

    Returns:
        True if the package is available (was already installed or was
        successfully installed).
    """
    cache_key = f"{pip_name}:{import_name}"

    # Fast path: already verified
    if cache_key in _installed_cache:
        return True

    # Check if already importable
    if _is_importable(import_name):
        _installed_cache.add(cache_key)
        return True

    logger.info("Package %s not found — attempting auto-install…", pip_name)
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", pip_name],
        capture_output=True,
        text=True,
        timeout=timeout,
    )

    if result.returncode != 0:
        logger.error(
            "Failed to install %s: %s",
            pip_name,
            result.stderr[:500] if result.stderr else "unknown error",
        )
        return False

    # Verify it imports now
    if _is_importable(import_name):
        logger.info("%s installed successfully.", pip_name)
        _installed_cache.add(cache_key)
        return True

    logger.error("%s installed but import %s still fails.", pip_name, import_name)
    return False


# ---------------------------------------------------------------------------
# Specific wrappers (convenience functions)
# ---------------------------------------------------------------------------


def ensure_kicad_sch_api() -> bool:
    """Ensure kicad-sch-api is installed (for schematic editing)."""
    return ensure_dependency("kicad-sch-api", "kicad_sch_api")


def ensure_kipy() -> bool:
    """Ensure kicad-python (kipy) is installed (for IPC board operations)."""
    return ensure_dependency("kicad-python", "kipy")


def ensure_cadquery() -> bool:
    """Ensure cadquery is installed (for STEP diff/audit).

    This replaces the older ``ensure_cadquery()`` in
    ``backends/library_utils_manager.py`` — callers should use this version.
    """
    return ensure_dependency("cadquery", "cadquery")


# ---------------------------------------------------------------------------
# Preemptive background download
# ---------------------------------------------------------------------------


async def _async_ensure_dependency(pip_name: str, import_name: str) -> bool:
    """Async wrapper that runs ensure_dependency in a thread executor."""
    loop = asyncio.get_event_loop()
    try:
        return await loop.run_in_executor(
            None, ensure_dependency, pip_name, import_name
        )
    except Exception as e:
        logger.error("Background install of %s failed: %s", pip_name, e)
        return False


def preload_for_toolset(toolset_name: str) -> None:
    """Start background download of dependencies for a specific toolset.

    Called when the LLM loads a toolset via ``kicad_load_toolset()``.
    At that point the LLM has seen the tool list for that toolset, so we
    proactively start downloading the required dependency in the background.

    Downloads run as asyncio background tasks so they don't block the response.
    By the time the LLM calls a specific operation, the dependency should
    already be installed.

    NOTE: This is NOT called on ``kicad_discover`` — only when a specific
    toolset is loaded, so we only download what's actually being explored.

    Args:
        toolset_name: The name of the toolset (e.g. ``"schematic_edit"``).
    """
    deps = TOOLSET_DEPS.get(toolset_name, [])
    if not deps:
        return

    for pip_name, import_name in deps:
        cache_key = f"{pip_name}:{import_name}"

        # Skip if already installed
        if cache_key in _installed_cache:
            continue

        # Skip if already downloading
        if cache_key in _pending_tasks:
            continue

        # Skip if already importable (fast check)
        if _is_importable(import_name):
            _installed_cache.add(cache_key)
            continue

        logger.info(
            "Preemptive download: starting background install of %s "
            "for toolset '%s' (LLM has seen these tools)",
            pip_name,
            toolset_name,
        )

        try:
            task = asyncio.create_task(
                _async_ensure_dependency(pip_name, import_name)
            )
            _pending_tasks[cache_key] = task
        except RuntimeError:
            # No event loop running (e.g. during module import) — skip
            logger.debug(
                "No event loop for background install of %s; will install on demand.",
                pip_name,
            )


def get_install_status() -> dict[str, Any]:
    """Get the installation status of all tracked dependencies.

    Returns a dict with installed, pending, and missing package lists.
    """
    installed = []
    pending = []
    missing = []

    for toolset, deps in TOOLSET_DEPS.items():
        for pip_name, import_name in deps:
            cache_key = f"{pip_name}:{import_name}"
            if cache_key in _installed_cache or _is_importable(import_name):
                installed.append({"package": pip_name, "import": import_name, "toolset": toolset})
            elif cache_key in _pending_tasks:
                pending.append({"package": pip_name, "import": import_name, "toolset": toolset})
            else:
                missing.append({"package": pip_name, "import": import_name, "toolset": toolset})

    return {
        "installed": installed,
        "pending": pending,
        "missing": missing,
        "total_tracked": sum(len(deps) for deps in TOOLSET_DEPS.values()),
    }
