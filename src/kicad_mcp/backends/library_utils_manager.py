"""
Clone-on-demand manager for KiCad library utility repositories.

Manages cloning and updating:
  - kicad-library-utils     (KLC checks, file format modules, symbol generators)
  - kicad-footprint-generator (parametric footprint generation, kilibs geometry)

Repos are cloned to a cache directory on first use and kept up-to-date with
periodic ``git pull`` operations.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

#: Cache root for cloned repos.  Override with ``KICAD_MCP_LIB_CACHE_DIR``.
CACHE_DIR: Path = Path(
    os.environ.get(
        "KICAD_MCP_LIB_CACHE_DIR",
        str(Path.home() / ".cache" / "kicad-eda-mcp"),
    )
)

#: How often (seconds) to ``git pull`` when ``ensure_repo`` is called.
#: Set to ``0`` to pull on every call (useful for testing).
UPDATE_INTERVAL_S: int = int(os.environ.get("KICAD_MCP_LIB_UPDATE_INTERVAL", "86400"))

#: Git base URL.
_GITLAB_BASE = "https://gitlab.com/kicad/libraries"

#: Repository definitions.
REPOS: dict[str, str] = {
    "kicad-library-utils": f"{_GITLAB_BASE}/kicad-library-utils.git",
    "kicad-footprint-generator": f"{_GITLAB_BASE}/kicad-footprint-generator.git",
}

#: Track last-pull timestamps to throttle updates.
_last_pull: dict[str, float] = {}

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def repo_path(name: str) -> Path:
    """Return the local filesystem path where *name* is (or will be) cloned."""
    return CACHE_DIR / name


def is_repo_available(name: str) -> bool:
    """True if *name* has already been cloned locally."""
    return (repo_path(name) / ".git").exists()


def ensure_repo(name: str, *, force_update: bool = False) -> Path:
    """Ensure that *name* is cloned and reasonably up-to-date.

    Returns the local :class:`Path` to the repository root.

    Raises
    ------
    RuntimeError
        If *name* is unknown or git is not available.
    """
    if name not in REPOS:
        raise RuntimeError(f"Unknown library repo: {name!r}. Known: {list(REPOS)}")

    path = repo_path(name)

    if not is_repo_available(name):
        _clone_repo(name, path)
        _last_pull[name] = time.time()
        return path

    # Throttle updates
    now = time.time()
    if force_update or (now - _last_pull.get(name, 0)) > UPDATE_INTERVAL_S:
        try:
            _pull_repo(name, path)
            _last_pull[name] = now
        except Exception as exc:  # noqa: BLE001
            logger.warning("git pull failed for %s: %s — using cached version", name, exc)

    return path


def get_common_path() -> Path:
    """Return the path to ``kicad-library-utils/common/`` (importable modules)."""
    return ensure_repo("kicad-library-utils") / "common"


def get_klc_check_path() -> Path:
    """Return the path to ``kicad-library-utils/klc-check/``."""
    return ensure_repo("kicad-library-utils") / "klc-check"


def get_symbol_generators_path() -> Path:
    """Return the path to ``kicad-library-utils/symbol-generators/``."""
    return ensure_repo("kicad-library-utils") / "symbol-generators"


def get_html_diff_path() -> Path:
    """Return the path to ``kicad-library-utils/html-diff/src/``."""
    return ensure_repo("kicad-library-utils") / "html-diff" / "src"


def get_tools_path() -> Path:
    """Return the path to ``kicad-library-utils/tools/``."""
    return ensure_repo("kicad-library-utils") / "tools"


def get_packages3d_path() -> Path:
    """Return the path to ``kicad-library-utils/packages3d/``."""
    return ensure_repo("kicad-library-utils") / "packages3d"


def get_generator_src_path() -> Path:
    """Return the path to ``kicad-footprint-generator/src/``."""
    return ensure_repo("kicad-footprint-generator") / "src"


def get_generator_path() -> Path:
    """Return the path to ``generate.py``."""
    return get_generator_src_path() / "generators" / "generate.py"


def get_kilibs_path() -> Path:
    """Return the path to ``kilibs/`` inside the footprint generator."""
    return get_generator_src_path() / "kilibs"


# ---------------------------------------------------------------------------
# Subprocess execution helpers
# ---------------------------------------------------------------------------


def run_script(
    script_path: Path,
    args: list[str],
    *,
    extra_pythonpath: list[Path] | None = None,
    cwd: Path | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """Run a Python script as a subprocess and capture output.

    Returns a dict with keys: ``returncode``, ``stdout``, ``stderr``.
    """
    env = dict(os.environ)
    paths = list(extra_pythonpath or [])
    # Always include the common/ directory for kicad-library-utils imports
    try:
        paths.append(get_common_path())
    except RuntimeError:
        pass
    if paths:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = os.pathsep.join(str(p) for p in paths) + (
            os.pathsep + existing if existing else ""
        )

    cmd = [sys.executable, str(script_path)] + args
    logger.debug("Running: %s (cwd=%s)", " ".join(cmd), cwd)

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
        # Prevent scripts that prompt on stdin (e.g. `generate.py --list` on
        # versions without that flag) from blocking forever (BUG: hung until the
        # MCP timeout). DEVNULL lets them fail fast with EOF instead.
        stdin=subprocess.DEVNULL,
    )
    return {
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def run_klc_check(script_name: str, args: list[str], **kw: Any) -> dict[str, Any]:
    """Convenience wrapper to run a script from ``klc-check/``."""
    script = get_klc_check_path() / script_name
    return run_script(script, args, **kw)


def run_symbol_generator(script_name: str, args: list[str], **kw: Any) -> dict[str, Any]:
    """Convenience wrapper to run a script from ``symbol-generators/``."""
    script = get_symbol_generators_path() / script_name
    return run_script(script, args, **kw)


def run_tool_script(script_name: str, args: list[str], **kw: Any) -> dict[str, Any]:
    """Convenience wrapper to run a script from ``tools/``."""
    script = get_tools_path() / script_name
    return run_script(script, args, **kw)


def run_footprint_generator(args: list[str], **kw: Any) -> dict[str, Any]:
    """Convenience wrapper to run ``generate.py`` from the footprint generator."""
    script = get_generator_path()
    # The generator needs both src/ and src/generators on the path
    extra_pp = [get_generator_src_path(), get_generator_src_path() / "generators"]
    return run_script(script, args, extra_pythonpath=extra_pp, **kw)


# ---------------------------------------------------------------------------
# Import helpers for kicad_mod.py / kicad_sym.py
# ---------------------------------------------------------------------------

_import_cache: dict[str, Any] = {}


def _import_from_common(module_name: str) -> Any:
    """Import *module_name* from ``kicad-library-utils/common/``.

    The path is inserted into ``sys.path`` on first call and cached.
    """
    if module_name in _import_cache:
        return _import_cache[module_name]

    import importlib

    common = str(get_common_path())
    if common not in sys.path:
        sys.path.insert(0, common)

    mod = importlib.import_module(module_name)
    _import_cache[module_name] = mod
    return mod


def get_kicad_mod():
    """Return the imported ``kicad_mod`` module (KicadMod class)."""
    return _import_from_common("kicad_mod")


def get_kicad_sym():
    """Return the imported ``kicad_sym`` module (KicadLibrary, KicadSymbol, etc.)."""
    return _import_from_common("kicad_sym")


def get_sexpr():
    """Return the imported ``sexpr`` module (parse_sexp, build_sexp, format_sexp)."""
    return _import_from_common("sexpr")


def get_boundingbox():
    """Return the imported ``boundingbox`` module (BoundingBox class)."""
    return _import_from_common("boundingbox")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _clone_repo(name: str, path: Path) -> None:
    """Clone *name* into *path* using ``git clone --depth 1``."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    url = REPOS[name]
    logger.info("Cloning %s from %s …", name, url)
    result = subprocess.run(
        ["git", "clone", "--depth", "1", url, str(path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Failed to clone {name}: {result.stderr.strip() or result.stdout.strip()}"
        )
    logger.info("Cloned %s successfully.", name)


def _pull_repo(name: str, path: Path) -> None:
    """Run ``git pull`` inside an already-cloned repo."""
    logger.debug("Pulling latest for %s …", name)
    result = subprocess.run(
        ["git", "pull"],
        cwd=str(path),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())


# ---------------------------------------------------------------------------
# Status / diagnostics
# ---------------------------------------------------------------------------


def status() -> dict[str, Any]:
    """Return a status report of all managed repos."""
    report: dict[str, Any] = {}
    for name in REPOS:
        p = repo_path(name)
        report[name] = {
            "available": is_repo_available(name),
            "path": str(p),
            "url": REPOS[name],
            "last_pull": _last_pull.get(name),
        }
    report["cache_dir"] = str(CACHE_DIR)
    return report


# ---------------------------------------------------------------------------
# Optional dependency management (cadquery for 3D operations)
# ---------------------------------------------------------------------------


def ensure_cadquery() -> bool:
    """Ensure cadquery is installed. Attempts ``pip install`` if missing.

    Returns True if cadquery is available (or was successfully installed).

    .. note::
       This is a thin wrapper around the centralized
       :func:`kicad_mcp.deps.ensure_cadquery` function.  New code should
       import from ``kicad_mcp.deps`` directly.
    """
    from ..deps import ensure_cadquery as _ensure_cadquery
    return _ensure_cadquery()
