"""
kicad_board_export router — all PCB export formats via kicad-cli (headless).

Operations: gerbers, pdf, svg, png, dxf, ps, drill, position, step, stl,
stpz, glb, 3dpdf, brep, ply, u3d, xao, vrml, stats, ipc2581, ipcd356, odb,
gencad, render, import, upgrade.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..framework import error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    "gerbers": "Export Gerber files. Params: input_file, output_dir, layers, exclude_refdes, exclude_value.",
    "pdf": "Export PDF plot. Params: input_file, output_dir, layers, black_and_white, theme, mirror.",
    "svg": "Export SVG plot. Params: input_file, output_dir, layers, black_and_white, theme.",
    "png": "Export PNG image. Params: input_file, output_dir, layers, black_and_white, dpi.",
    "dxf": "Export DXF. Params: input_file, output_dir, layers.",
    "ps": "Export PostScript. Params: input_file, output_dir, layers.",
    "drill": "Export Excellon drill files. Params: input_file, output_dir, generate_map, map_format.",
    "position": "Export pick-and-place position file. Params: input_file, output_file, side, format, units.",
    "step": "Export STEP 3D model. Params: input_file, output_file.",
    "stl": "Export STL 3D model. Params: input_file, output_file.",
    "stpz": "Export compressed STEP (STPZ). Params: input_file, output_file.",
    "glb": "Export GLB (binary glTF) 3D model. Params: input_file, output_file.",
    "3dpdf": "Export 3D PDF. Params: input_file, output_file.",
    "brep": "Export BREP (OCCT) 3D model. Params: input_file, output_file.",
    "ply": "Export PLY 3D model. Params: input_file, output_file.",
    "u3d": "Export U3D 3D model. Params: input_file, output_file.",
    "xao": "Export XAO 3D model. Params: input_file, output_file.",
    "vrml": "Export VRML 3D model. Params: input_file, output_file.",
    "stats": "Export board statistics (JSON). Params: input_file, output_file, units.",
    "ipc2581": "Export IPC-2581 manufacturing data. Params: input_file, output_file, compress.",
    "ipcd356": "Export IPC-D-356 netlist. Params: input_file, output_file.",
    "odb": "Export ODB++ manufacturing data. Params: input_file, output_file.",
    "gencad": "Export GenCAD format. Params: input_file, output_dir.",
    "hpgl": "Export HPGL (Hewlett-Packard Graphics Language). NOTE: Non-functional in KiCad 10+ (deprecated). Works on KiCad 9. Params: input_file, output_dir.",
    "render": "Render a 3D raytraced image (PNG). Params: input_file, output_file, width, height, side, quality.",
    "import": "Import a non-KiCad PCB (Altium/Eagle/EasyEDA/CADSTAR/PADS/etc). Params: input_file, output_file, format.",
    "upgrade": "Upgrade PCB file to current format. Params: input_file, force.",
}


@router("kicad_board_export", "Export PCB to all manufacturing/output formats via kicad-cli (headless, no GUI needed).", OPERATIONS, timeout=600)
async def kicad_board_export(
    operation: str,
    input_file: str = "",
    output_dir: str = "",
    output_file: str = "",
    layers: str | list[str] | None = None,
    exclude_refdes: bool = False,
    exclude_value: bool = False,
    black_and_white: bool = False,
    theme: str | None = None,
    mirror: bool = False,
    negative: bool = False,
    dpi: int | None = None,
    generate_map: bool = True,
    map_format: str = "pdf",
    side: str = "both",
    format: str = "ascii",
    units: str = "mm",
    smd_only: bool = False,
    compress: bool = False,
    width: int = 1024,
    height: int = 768,
    quality: str = "high",
    force: bool = False,
) -> dict[str, Any]:
    """PCB export router — all formats via kicad-cli."""
    if not input_file:
        return error("input_file is required")

    cli = get_cli_backend()

    if operation == "gerbers":
        return _wrap(cli.pcb_export_gerbers(input_file, output_dir, layers, exclude_refdes, exclude_value))
    elif operation == "pdf":
        return _wrap(cli.pcb_export_pdf(input_file, output_dir, layers, mirror, black_and_white, theme, negative))
    elif operation == "svg":
        return _wrap(cli.pcb_export_svg(input_file, output_dir, layers, black_and_white, theme, mirror))
    elif operation == "png":
        # `pcb export png` exists in newer KiCad but NOT in 10.0.x. Detect and
        # report clearly instead of returning a cryptic CLI parse error.
        if "png" not in _pcb_export_formats():
            return error(
                "PNG export is not supported by this KiCad version's kicad-cli "
                "(added in a newer release). Use 'svg' or 'pdf' instead, or render "
                "from the GUI."
            )
        return _wrap(cli.pcb_export_png(input_file, output_dir, layers, black_and_white, theme, dpi))
    elif operation == "dxf":
        return _wrap(cli._pcb_export("dxf", input_file, output_dir, _layers_arg(layers)))
    elif operation == "ps":
        return _wrap(cli._pcb_export("ps", input_file, output_dir, _layers_arg(layers)))
    elif operation == "drill":
        # kicad-cli drill map formats: pdf, gerberx2, ps, dxf, svg.
        # Normalize common aliases ("gerber" -> "gerberx2") so the default and
        # legacy callers don't hit "Invalid map format specified".
        _VALID_DRILL_MAP = {"pdf", "gerberx2", "ps", "dxf", "svg"}
        _mf = map_format.strip().lower() if map_format else "pdf"
        if _mf == "gerber":
            _mf = "gerberx2"
        if _mf not in _VALID_DRILL_MAP:
            _mf = "pdf"
        return _wrap(cli.pcb_export_drill(input_file, output_dir, generate_map=generate_map, map_format=_mf))
    elif operation == "position":
        return _wrap(cli.pcb_export_position(input_file, output_file, side, format, units, smd_only))
    elif operation == "step":
        return _wrap(cli.pcb_export_step(input_file, output_file))
    elif operation in ("stl", "stpz", "glb", "3dpdf", "brep", "ply", "u3d", "xao", "vrml"):
        fmt = "3dpdf" if operation == "3dpdf" else operation
        extra = ["--force"] if force else []
        return _wrap(cli._pcb_export(fmt, input_file, output_file, extra))
    elif operation == "stats":
        return _wrap(cli.pcb_export_stats(input_file, output_file, units=units))
    elif operation == "ipc2581":
        return _wrap(cli.pcb_export_ipc2581(input_file, output_file, compress))
    elif operation == "ipcd356":
        return _wrap(cli._pcb_export("ipcd356", input_file, output_file))
    elif operation == "odb":
        return _wrap(cli.pcb_export_odb(input_file, output_file))
    elif operation == "gencad":
        return _wrap(cli._pcb_export("gencad", input_file, output_dir))
    elif operation == "hpgl":
        return _wrap(cli._pcb_export("hpgl", input_file, output_dir))
    elif operation == "render":
        return _wrap(cli.pcb_render(input_file, output_file, width, height, side, quality))
    elif operation == "import":
        return _wrap(cli.pcb_import(input_file, output_file, format))
    elif operation == "upgrade":
        return _wrap(cli.pcb_upgrade(input_file, force))

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")


_PCB_EXPORT_FORMATS_CACHE: list[str] | None = None


def _pcb_export_formats() -> list[str]:
    """Return the list of subcommands supported by ``kicad-cli pcb export`` (cached)."""
    global _PCB_EXPORT_FORMATS_CACHE
    if _PCB_EXPORT_FORMATS_CACHE is not None:
        return _PCB_EXPORT_FORMATS_CACHE
    import re
    import subprocess

    try:
        cli_path = get_cli_backend().cli_path
        proc = subprocess.run(
            [cli_path, "pcb", "export", "--help"], capture_output=True, text=True, timeout=10
        )
        text = proc.stdout + proc.stderr
        # The usage line lists subcommands as {a,b,c,...}
        m = re.search(r"\{([^}]+)\}", text)
        if m:
            _PCB_EXPORT_FORMATS_CACHE = [f.strip() for f in m.group(1).split(",")]
        else:
            _PCB_EXPORT_FORMATS_CACHE = []
    except Exception:
        _PCB_EXPORT_FORMATS_CACHE = []
    return _PCB_EXPORT_FORMATS_CACHE


def _layers_arg(layers: str | list[str] | None) -> list[str]:
    """Convert layers param to CLI args."""
    if layers is None:
        return []
    layer_str = layers if isinstance(layers, str) else ",".join(layers)
    return ["--layers", layer_str]


def _wrap(result: dict[str, Any]) -> dict[str, Any]:
    """Wrap a CLI backend result into an ok/error response."""
    if result.get("ok"):
        return ok(
            {
                "output_file": result.get("output_file"),
                "stdout": result.get("stdout", "")[:2000],
                "stats": result.get("stats"),
            },
            message=f"Export successful: {result.get('output_file', 'done')}",
        )
    # Surface validation errors (which have 'error' but no 'returncode')
    # alongside subprocess errors (which have 'returncode' and 'stderr').
    detail = result.get("stderr", "") or result.get("error", "")
    rc = result.get("returncode", "validation")
    return error(
        f"Export failed (exit {rc})",
        error_detail=detail[:2000] if detail else "",
        data={"stdout": result.get("stdout", "")[:1000]},
    )
