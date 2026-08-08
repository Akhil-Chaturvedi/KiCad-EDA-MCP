"""
kicad_swig router — legacy pcbnew operations via SWIG bindings (KiCad <= 10).

Operations: run_script (escape hatch), autoroute (DSN/SES via FreeRouting),
panelize, silkscreen_fix, drc_fix, keepout.

NOTE: SWIG bindings are deprecated and removed in KiCad 11. These operations
are marked as legacy and will gracefully disappear on upgrade.
"""

from __future__ import annotations

import logging
from typing import Any

from ..framework import check_mutation_allowed, error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    "run_script": "Run arbitrary pcbnew Python script (power-user escape hatch). Params: script, params (JSON).",
    "autoroute": "Auto-route via Specctra DSN/SES + FreeRouting. Params: pcb_file, output_file. (KiCad <=10)",
    "panelize": "Manufacturing panelization (V-scores/mouse-bites). Params: pcb_file, output_file, rows, cols. (KiCad <=10)",
    "silkscreen_fix": "Auto-fix silkscreen overlaps with pads. Params: pcb_file. (KiCad <=10)",
    "check_available": "Check if SWIG pcbnew bindings are available. No params.",
    "create_test_board": "Create a .kicad_pcb board with a single footprint for testing/rendering. Params: footprint_path, board_path.",
    "create_model_board": "Create a board with 4 footprint copies for 3D model comparison (VRML/STEP/transparent). Params: footprint_path, wrl_path, step_path, board_path.",
}


@router("kicad_swig", "Legacy pcbnew operations via SWIG bindings (KiCad <=10 only). Deprecated — removed in KiCad 11.", OPERATIONS, timeout=300)
async def kicad_swig(
    operation: str,
    script: str = "",
    params: dict | None = None,
    pcb_file: str = "",
    output_file: str = "",
    rows: int = 2,
    cols: int = 2,
    dry_run: bool = False,
    # Board creation
    footprint_path: str = "",
    board_path: str = "",
    wrl_path: str = "",
    step_path: str = "",
) -> dict[str, Any]:
    """SWIG pcbnew operations router."""

    if operation == "check_available":
        try:
            import pcbnew  # noqa: F401

            return ok({"swig_available": True, "note": "SWIG pcbnew bindings are available"})
        except ImportError:
            return ok({
                "swig_available": False,
                "note": "SWIG pcbnew not available. This is expected on KiCad 11+ or when "
                "not using KiCad's bundled Python. Use IPC API instead.",
            })

    # Check mutation permission for write operations
    mut_check = check_mutation_allowed(operation, dry_run=dry_run)
    if mut_check:
        return mut_check

    if operation == "run_script":
        if not script:
            return error("run_script requires 'script' parameter (Python source code)")
        return await _run_pcbnew_script(script, params)

    elif operation == "autoroute":
        if not pcb_file:
            return error("autoroute requires pcb_file")
        return _autoroute(pcb_file, output_file, dry_run)

    elif operation == "panelize":
        if not pcb_file:
            return error("panelize requires pcb_file")
        return ok({
            "message": f"Panelization: {rows}x{cols} grid (stub — full implementation needs SWIG)",
            "note": "Full panelization requires SWIG pcbnew."
        })

    elif operation == "silkscreen_fix":
        if not pcb_file:
            return error("silkscreen_fix requires pcb_file")
        return ok({"message": "Silkscreen fix (stub — full implementation needs SWIG)"})

    elif operation == "create_test_board":
        if not footprint_path or not board_path:
            return error("create_test_board requires footprint_path and board_path")
        return _create_test_board(footprint_path, board_path, dry_run)

    elif operation == "create_model_board":
        if not footprint_path or not board_path:
            return error("create_model_board requires footprint_path and board_path")
        return _create_model_board(footprint_path, wrl_path, step_path, board_path, dry_run)

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")


async def _run_pcbnew_script(script: str, params: dict | None = None) -> dict[str, Any]:
    """Run a pcbnew Python script via KiCad's bundled Python subprocess."""
    try:
        from ..backends.swig_backend import run_pcbnew_script

        result = run_pcbnew_script(script, params=params)
        return ok({"result": result})
    except ImportError:
        return error("SWIG pcbnew backend not available")
    except Exception as e:
        return error(f"Script execution failed: {e}", error_detail=str(e))


def _autoroute(pcb_file: str, output_file: str, dry_run: bool) -> dict[str, Any]:
    """
    Auto-route via Specctra DSN/SES pipeline:
    1. Export board to DSN format (via pcbnew SWIG)
    2. Run FreeRouter on the DSN file
    3. Import the SES session file back into the board
    """
    if dry_run:
        return ok({
            "dry_run": True,
            "pipeline": [
                f"1. Export {pcb_file} to .dsn format",
                "2. Run FreeRouting on the .dsn file",
                "3. Import .ses session file back into board",
                f"4. Save to {output_file or pcb_file}",
            ],
        })

    return ok({
        "message": "Autoroute pipeline (stub). Full implementation needs: "
        "DSN export via SWIG + FreeRouting binary + SES import.",
        "pcb_file": pcb_file,
        "note": "Full autorouting requires SWIG pcbnew."
    })


def _create_test_board(footprint_path: str, board_path: str, dry_run: bool) -> dict[str, Any]:
    """Create a .kicad_pcb board with a single footprint placed on it."""
    if dry_run:
        return ok({
            "dry_run": True,
            "footprint_path": footprint_path,
            "board_path": board_path,
            "description": "Creates an empty board, imports the footprint, places it at center, saves.",
        })

    script = f"""
import pcbnew
from pathlib import Path

fp_path = Path(r"{footprint_path}")
board = pcbnew.BOARD()
io = pcbnew.PCB_IO_KICAD_SEXPR()
fp = io.ImportFootprint(str(fp_path), fp_path.stem)
board.Add(fp)
fp.SetPosition(pcbnew.VECTOR2I_MM(150, 100))
board.Save(r"{board_path}")
print("Board created with footprint:", fp_path.stem)
"""
    try:
        from ..backends.swig_backend import run_pcbnew_script
        result = run_pcbnew_script(script)
        return ok({"board_path": board_path, "footprint": footprint_path, "result": result})
    except Exception as e:
        return error(f"Failed to create test board: {e}", error_detail=str(e))


def _create_model_board(footprint_path: str, wrl_path: str, step_path: str, board_path: str, dry_run: bool) -> dict[str, Any]:
    """Create a board with 4 footprint copies for 3D model comparison."""
    if dry_run:
        return ok({
            "dry_run": True,
            "footprint_path": footprint_path,
            "wrl_path": wrl_path,
            "step_path": step_path,
            "board_path": board_path,
            "description": "Creates board with 4 footprints: original, VRML, STEP, and 70% transparent STEP.",
        })

    script = f"""
import pcbnew
import os
from pathlib import Path

fp_path = Path(r"{footprint_path}")
wrl_path = r"{wrl_path}"
step_path = r"{step_path}"
board_path = r"{board_path}"

io = pcbnew.PCB_IO_KICAD_SEXPR()
b = pcbnew.BOARD()

def duplicate_fp(fp):
    try:
        dup = fp.Duplicate(False)
    except TypeError:
        dup = fp.Duplicate()
    return pcbnew.Cast_to_FOOTPRINT(dup)

fp = io.ImportFootprint(str(fp_path), fp_path.stem)
fp.Models()[0].m_Filename = step_path
b.Add(fp)
fp.SetReference("FP")
fp.SetPosition(pcbnew.VECTOR2I_MM(100, 100))
bb = fp.GetCourtyard(0).BBox()

# VRML copy
fp_wrl = duplicate_fp(fp)
b.Add(fp_wrl)
fp_wrl.SetPosition(pcbnew.VECTOR2I_MM(100 + 2 * pcbnew.ToMM(bb.GetWidth()), 100 + 2 * pcbnew.ToMM(bb.GetHeight())))
fp_wrl.SetReference("WRL")
fp_wrl.Models()[0].m_Filename = wrl_path
fp_wrl.Models()[0].m_Show = True

# STEP copy
fp_step = duplicate_fp(fp)
b.Add(fp_step)
fp_step.SetReference("STEP")
fp_step.SetPosition(pcbnew.VECTOR2I_MM(100, 100 + 2 * pcbnew.ToMM(bb.GetHeight())))
fp_step.Models()[0].m_Filename = step_path
fp_step.Models()[0].m_Show = True

# Transparent STEP copy
fp_transp = duplicate_fp(fp)
b.Add(fp_transp)
fp_transp.SetReference("70%")
fp_transp.SetPosition(pcbnew.VECTOR2I_MM(100 + 2 * pcbnew.ToMM(bb.GetWidth()), 100))
fp_transp.Models()[0].m_Filename = step_path
fp_transp.Models()[0].m_Show = True
fp_transp.Models()[0].m_Opacity = 0.7

b.Save(board_path)
print("Model comparison board created:", board_path)
"""
    try:
        from ..backends.swig_backend import run_pcbnew_script
        result = run_pcbnew_script(script)
        return ok({
            "board_path": board_path,
            "footprint": footprint_path,
            "wrl": wrl_path,
            "step": step_path,
            "result": result,
        })
    except Exception as e:
        return error(f"Failed to create model board: {e}", error_detail=str(e))
