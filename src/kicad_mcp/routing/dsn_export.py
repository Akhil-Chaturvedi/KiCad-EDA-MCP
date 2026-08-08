"""
DSN export — stage Specctra DSN file for Freerouting.

We do NOT generate DSN ourselves (that would be 1500+ lines of complex format
conversion). Instead, we use KiCad's built-in Specctra DSN exporter:

  1. SWIG ExportSpecctraDSN (KiCad ≤10) — headless, fully autonomous
  2. Sidecar .dsn file — user exported from KiCad GUI
  3. Ask user to export — human-in-the-loop fallback for KiCad 11+

"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def export_dsn(pcb_path: str | Path, dsn_path: str | Path | None = None) -> tuple[Path | None, str | None]:
    """Stage a Specctra DSN file for Freerouting.

    Strategy (in priority order):
      1. SWIG ExportSpecctraDSN (KiCad ≤10) — fully autonomous
      2. Sidecar .dsn file next to .kicad_pcb
      3. User-exported .dsn in common locations

    Args:
        pcb_path: Path to the .kicad_pcb file.
        dsn_path: Desired output path for the DSN file (optional).

    Returns:
        Tuple of (dsn_path, error_message). If successful, dsn_path is the
        Path to the staged DSN file and error_message is None. If failed,
        dsn_path is None and error_message explains what to do.
    """
    pcb = Path(pcb_path)
    if dsn_path:
        dsn = Path(dsn_path)
    else:
        dsn = pcb.with_suffix(".dsn")

    # Ensure output directory exists
    dsn.parent.mkdir(parents=True, exist_ok=True)

    # Strategy 1: Sidecar .dsn file (fast — skip slow SWIG if DSN already exists)
    # Check if sidecar exists AND is newer than the PCB file
    sidecar = pcb.with_suffix(".dsn")
    if sidecar.exists() and sidecar.stat().st_size > 100:
        import os

        pcb_mtime = os.path.getmtime(pcb) if pcb.exists() else 0
        dsn_mtime = os.path.getmtime(sidecar)
        if dsn_mtime >= pcb_mtime:
            logger.info("Using fresh sidecar DSN file: %s", sidecar)
            if sidecar != dsn:
                import shutil

                shutil.copy2(sidecar, dsn)
            return dsn, None
        else:
            logger.info("Sidecar DSN is older than PCB — will re-export")

    # Strategy 2: SWIG ExportSpecctraDSN (KiCad ≤10) — slower but always fresh
    dsn_from_swig = _try_swig_export(pcb, dsn)
    if dsn_from_swig is not None:
        return dsn_from_swig, None

    # Strategy 3: Check common user-export locations
    common_locations = [
        pcb.parent / f"{pcb.stem}.dsn",
        pcb.parent / "routing" / f"{pcb.stem}.dsn",
        pcb.parent / "output" / "routing" / f"{pcb.stem}.dsn",
    ]
    for loc in common_locations:
        if loc.exists() and loc.stat().st_size > 100:
            logger.info("Found user-exported DSN at: %s", loc)
            import shutil

            shutil.copy2(loc, dsn)
            return dsn, None

    # All strategies failed — ask user to export from GUI
    return None, (
        f"DSN export requires KiCad GUI. Open the PCB in KiCad and use "
        f"File > Export > Specctra DSN, then save as '{dsn}'. "
        f"Alternatively, if you have KiCad ≤10, the SWIG pcbnew.ExportSpecctraDSN() "
        f"function should work automatically — check that KiCad's Python is on PATH."
    )


def _try_swig_export(pcb_path: Path, dsn_path: Path) -> Path | None:
    """Try to export DSN using pcbnew.ExportSpecctraDSN() via KiCad's bundled Python.

    This is a READ-ONLY operation — it loads the board from file into a
    separate Python object and exports DSN from it. It does NOT affect the
    running KiCad instance connected via IPC API.

    Uses KiCad's bundled Python (which has pcbnew) via subprocess, so it works
    even when the MCP server runs on system Python without pcbnew.

    Works on KiCad ≤10 (SWIG bindings deprecated in 10, removed in 11).
    """
    try:
        from ..backends.swig_backend import run_pcbnew_script

        logger.info("Attempting DSN export via KiCad's bundled Python from %s", pcb_path)

        # Use raw strings with forward slashes for cross-platform compatibility
        pcb_str = str(pcb_path).replace("\\", "/")
        dsn_str = str(dsn_path).replace("\\", "/")

        script = f"""
import pcbnew
import json
import os

board = pcbnew.LoadBoard(r"{pcb_str}")
pcbnew.ExportSpecctraDSN(board, r"{dsn_str}")

exists = os.path.exists(r"{dsn_str}")
size = os.path.getsize(r"{dsn_str}") if exists else 0

print(json.dumps({{"success": exists, "size": size}}))
"""

        result = run_pcbnew_script(script, timeout=60.0)

        if result.get("success") and result.get("size", 0) > 100:
            logger.info(
                "DSN export successful via KiCad Python: %s (%d bytes)",
                dsn_path,
                result["size"],
            )
            return dsn_path
        else:
            logger.warning("DSN export via KiCad Python returned but file is empty or missing")
            return None

    except RuntimeError as e:
        # KiCad Python not found or script failed
        logger.debug("DSN export via KiCad Python not available: %s", e)
        return None
    except Exception as e:
        logger.warning("DSN export via KiCad Python failed: %s", e)
        return None


def get_dsn_export_status(pcb_path: str | Path) -> dict[str, Any]:
    """Check what DSN export strategies are available for a given PCB file.

    Useful for the AI to know before attempting routing.
    """
    pcb = Path(pcb_path)
    sidecar = pcb.with_suffix(".dsn")

    # Check SWIG availability
    swig_available = False
    try:
        import pcbnew  # noqa: F401

        swig_available = True
    except ImportError:
        pass

    # Check sidecar
    sidecar_available = sidecar.exists() and sidecar.stat().st_size > 100

    return {
        "swig_available": swig_available,
        "sidecar_available": sidecar_available,
        "sidecar_path": str(sidecar) if sidecar_available else None,
        "ready": swig_available or sidecar_available,
        "strategy": (
            "swig" if swig_available
            else ("sidecar" if sidecar_available else "manual_gui_export")
        ),
    }
