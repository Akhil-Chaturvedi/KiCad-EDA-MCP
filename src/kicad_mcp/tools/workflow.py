"""
kicad_workflow router — high-level LLM-friendly workflow composers.

These chain multiple low-level operations into single, intent-driven calls.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ..framework import error, ok, router

# ---------------------------------------------------------------------------
# Default PCB template — includes layers, setup, and a 100×80 mm board outline.
# Without layers and an Edge.Cuts outline, kicad-cli crashes on export ops
# (gerbers, drill, position, svg, etc.).
# ---------------------------------------------------------------------------
_DEFAULT_PCB_TEMPLATE = """\
(kicad_pcb (version 20241229) (generator "kicad-eda-mcp") (generator_version "10.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (40 "Dwgs.User" user "User.Drawings")
    (41 "Cmts.User" user "User.Comments")
    (42 "Eco1.User" user "User.Eco1")
    (43 "Eco2.User" user "User.Eco2")
    (44 "Edge.Cuts" user)
    (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
  (setup
    (pad_to_mask_clearance 0)
    (allow_soldermask_bridges_in_footprints no)
    (tenting front back)
    (pcbplotparams
      (layerselection 0x00010fc_ffffffff)
      (plot_on_all_layers_selection 0x0000000_00000000)
      (disableapertmacros no)
      (usegerberextensions no)
      (usegerberattributes yes)
      (usegerberadvancedattributes yes)
      (creategerberjobfile yes)
      (dashed_line_dash_ratio 12.000000)
      (dashed_line_gap_ratio 3.000000)
      (svgprecision 4)
      (plotframeref no)
      (viasonmask no)
      (mode 1)
      (useauxorigin no)
      (hpglpennumber 1)
      (hpglpenspeed 20)
      (hpglpendiameter 15.000000)
      (pdf_front_fp_property_popups yes)
      (pdf_back_fp_property_popups yes)
      (dxfpolygonmode yes)
      (dxfimperialunits yes)
      (dxfusepcbnewfont yes)
      (psnegative no)
      (psa4output no)
      (plotreference yes)
      (plotvalue yes)
      (plotfptext yes)
      (plotinvisibletext no)
      (sketchpadsonfab no)
      (subtractmaskfromsilk no)
      (outputformat 1)
      (mirror no)
      (drillshape 1)
      (scaleselection 1)
      (outputdirectory "")
    )
  )
  (net 0 "")
  (gr_line (start 25.4 25.4) (end 125.4 25.4)
    (stroke (width 0.1) (type default))
    (layer "Edge.Cuts")
  )
  (gr_line (start 125.4 25.4) (end 125.4 105.4)
    (stroke (width 0.1) (type default))
    (layer "Edge.Cuts")
  )
  (gr_line (start 125.4 105.4) (end 25.4 105.4)
    (stroke (width 0.1) (type default))
    (layer "Edge.Cuts")
  )
  (gr_line (start 25.4 105.4) (end 25.4 25.4)
    (stroke (width 0.1) (type default))
    (layer "Edge.Cuts")
  )
)
"""

OPERATIONS = {
    "get_board_summary": "Get a read-only digest: footprint count, net count, layers, DRC status. Params: pcb_file.",
    "full_design_check": "Run ERC + DRC and return a combined report. Params: sch_file, pcb_file.",
    "export_manufacturing_package": "Export Gerbers + drill + position + BOM in one call. Params: pcb_file, sch_file, output_dir.",
    "schematic_to_pcb": "Export netlist from schematic and import to board. Params: sch_file, pcb_file.",
    "create_project": "Create a new KiCad project from template. Params: path, name.",
    "list_available_exports": "List export formats available for a board/schematic. Params: pcb_file.",
}


@router("kicad_workflow", "High-level workflow composers that chain multiple operations into single calls.", OPERATIONS, timeout=600)
async def kicad_workflow(
    operation: str,
    pcb_file: str = "",
    sch_file: str = "",
    output_dir: str = "",
    path: str = "",
    name: str = "",
) -> dict[str, Any]:
    if operation == "get_board_summary":
        if not pcb_file:
            return error("pcb_file is required")
        return await _board_summary(pcb_file)

    elif operation == "full_design_check":
        if not sch_file or not pcb_file:
            return error("full_design_check requires sch_file and pcb_file")
        return await _full_check(sch_file, pcb_file)

    elif operation == "export_manufacturing_package":
        if not pcb_file:
            return error("export_manufacturing_package requires pcb_file")
        return await _export_package(pcb_file, sch_file, output_dir)

    elif operation == "schematic_to_pcb":
        if not sch_file or not pcb_file:
            return error("schematic_to_pcb requires sch_file and pcb_file")
        return await _sch_to_pcb(sch_file, pcb_file)

    elif operation == "create_project":
        if not path or not name:
            return error("create_project requires path and name")
        return _create_project(path, name)

    elif operation == "list_available_exports":
        return ok({
            "pcb_exports": ["gerbers", "pdf", "svg", "png", "dxf", "drill", "position", "step", "stl", "stats", "ipc2581", "odb", "render"],
            "sch_exports": ["pdf", "svg", "png", "bom", "netlist"],
            "note": "Use kicad_board_export or kicad_schematic routers with these operation names.",
        })

    return error(f"Unknown operation: {operation!r}")


def _parse_stats_area(board: Any) -> float | None:
    """Extract a numeric board area (mm^2) from the kicad-cli stats 'board' object.

    The CLI emits the area as a localized string like ``"1942.261 mm²"``; pull out
    the leading number. (BUG-30: previously the code read a non-existent top-level
    'board_area' key and always returned None.)
    """
    if not isinstance(board, dict):
        return None
    area = board.get("area")
    if isinstance(area, (int, float)):
        return float(area)
    if isinstance(area, str):
        import re

        m = re.match(r"\s*([0-9]*\.?[0-9]+)", area)
        if m:
            return float(m.group(1))
    return None


def _parse_stats_component_count(components: Any) -> int | None:
    """Extract total component count from the kicad-cli stats 'components' object.

    The CLI nests the grand total at ``components.total.total``.
    (BUG-30: previously read a non-existent 'component_count' key.)
    """
    if isinstance(components, dict):
        total = components.get("total")
        if isinstance(total, dict):
            val = total.get("total")
            if isinstance(val, int):
                return val
            if isinstance(val, str) and val.isdigit():
                return int(val)
        elif isinstance(total, int):
            return total
    return None


async def _board_summary(pcb_file: str) -> dict[str, Any]:
    """Get board summary via CLI stats."""
    from ..backends.cli_backend import get_cli_backend

    output = str(Path(pcb_file).with_suffix(".stats.json"))
    cli = get_cli_backend()
    result = cli.pcb_export_stats(pcb_file, output)
    stats = result.get("stats", {}) or {}
    return ok({
        "pcb_file": pcb_file,
        "stats": stats,
        "board_area_mm2": _parse_stats_area(stats.get("board")),
        "footprint_count": _parse_stats_component_count(stats.get("components")),
    })


async def _full_check(sch_file: str, pcb_file: str) -> dict[str, Any]:
    """Run ERC + DRC and combine results."""
    from ..backends.cli_backend import get_cli_backend

    cli = get_cli_backend()
    erc_result = cli.sch_erc(sch_file, output_file=str(Path(sch_file).with_suffix(".erc.json")))
    drc_result = cli.pcb_drc(pcb_file, output_file=str(Path(pcb_file).with_suffix(".drc.json")))

    return ok({
        "erc": {
            "ok": erc_result.get("ok"),
            "violations_found": erc_result.get("violations_found"),
            "report": erc_result.get("report"),
        },
        "drc": {
            "ok": drc_result.get("ok"),
            "violations_found": drc_result.get("violations_found"),
            "report": drc_result.get("report"),
        },
        "summary": "Both checks complete" if erc_result.get("ok") and drc_result.get("ok") else "Issues found",
    })


async def _export_package(pcb_file: str, sch_file: str, output_dir: str) -> dict[str, Any]:
    """Export complete manufacturing package."""
    from ..backends.cli_backend import get_cli_backend

    if not output_dir:
        output_dir = str(Path(pcb_file).parent / "manufacturing")
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    cli = get_cli_backend()
    results: list[dict] = []

    # Gerbers
    r = cli.pcb_export_gerbers(pcb_file, output_dir)
    results.append({"step": "gerbers", "ok": r.get("ok", False)})

    # Drill
    r = cli.pcb_export_drill(pcb_file, output_dir)
    results.append({"step": "drill", "ok": r.get("ok", False)})

    # Position
    r = cli.pcb_export_position(pcb_file, str(Path(output_dir) / "position.pos"))
    results.append({"step": "position", "ok": r.get("ok", False)})

    # BOM (if schematic provided)
    if sch_file:
        r = cli.sch_export_bom(sch_file, str(Path(output_dir) / "bom.csv"))
        results.append({"step": "bom", "ok": r.get("ok", False)})

    return ok({
        "output_dir": output_dir,
        "steps": results,
        "all_ok": all(s["ok"] for s in results),
    }, message=f"Manufacturing package exported to {output_dir}")


async def _sch_to_pcb(sch_file: str, pcb_file: str) -> dict[str, Any]:
    """Export netlist from schematic and import to board."""
    from ..backends.cli_backend import get_cli_backend

    cli = get_cli_backend()
    netlist_path = str(Path(sch_file).with_suffix(".net"))

    # Export netlist
    r = cli.sch_export_netlist(sch_file, netlist_path, fmt="kicadsexpr")
    if not r.get("ok"):
        return error("Failed to export netlist from schematic")

    # Import to board via IPC (if available)
    from ..backends.ipc_backend import get_board

    board = get_board()
    if board:
        result = board.import_netlist(netlist_path)
        return ok({
            "netlist_exported": True,
            "imported": True,
            "new_footprints": result.new_footprint_count,
            "errors": result.error_count,
            "warnings": result.warning_count,
        })
    else:
        return ok({
            "netlist_exported": True,
            "imported": False,
            "netlist_path": netlist_path,
            "message": "Netlist exported. Import to board manually or start KiCad with IPC.",
        })


def _create_project(path: str, name: str) -> dict[str, Any]:
    """Create a new KiCad project from template."""
    project_dir = Path(path) / name
    project_dir.mkdir(parents=True, exist_ok=True)

    pro_file = project_dir / f"{name}.kicad_pro"
    sch_file = project_dir / f"{name}.kicad_sch"
    pcb_file = project_dir / f"{name}.kicad_pcb"

    # Minimal project file
    pro_file.write_text('{\n  "board": {},\n  "sheets": [["", "Root"]]\n}\n', encoding="utf-8")
    sch_file.write_text('(kicad_sch (version 20240130) (generator "eeschema") (uuid "00000000-0000-0000-0000-000000000000") (paper "A4"))\n', encoding="utf-8")

    # Board template with layers, setup, and a default 100×80 mm outline.
    # Without layers and an Edge.Cuts outline, kicad-cli crashes on export.
    pcb_file.write_text(_DEFAULT_PCB_TEMPLATE, encoding="utf-8")

    return ok({
        "project_path": str(pro_file),
        "files_created": [str(pro_file), str(sch_file), str(pcb_file)],
    }, message=f"Project '{name}' created at {project_dir}")
