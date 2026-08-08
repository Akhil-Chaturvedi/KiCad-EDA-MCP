"""
kicad_schematic router — schematic ERC, exports, and upgrade via kicad-cli.

Operations: erc, export_pdf, export_svg, export_png, export_dxf, export_ps,
export_hpgl, export_bom, export_netlist, export_python_bom, upgrade.
"""

from __future__ import annotations

import logging
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..framework import error, ok, router

logger = logging.getLogger(__name__)

def _build_operations() -> dict[str, str]:
    """Build the operations dict, hiding PNG export on KiCad 10+.

    kicad-cli ``sch export png`` is not available in KiCad 10.x, so we hide
    the operation from the LLM to avoid presenting a non-functional tool.
    """
    ops = {
        "erc": "Run Electrical Rules Check on a schematic. Params: input_file, output_file, severity filters.",
        "export_pdf": "Export schematic to PDF. Params: input_file, output_file, black_and_white, theme, pages.",
        "export_svg": "Export schematic to SVG. Params: input_file, output_dir, black_and_white, theme, pages.",
        "export_dxf": "Export schematic to DXF. Params: input_file, output_dir, black_and_white, pages.",
        "export_ps": "Export schematic to PostScript. Params: input_file, output_dir, pages.",
        "export_hpgl": "Export schematic to HPGL (pen plotter format). NOTE: Non-functional in KiCad 10+ (deprecated). Works on KiCad 9. Params: input_file, output_dir, pages, pen_size.",
        "export_bom": "Export Bill of Materials. Params: input_file, output_file, fields, group_by, exclude_dnp.",
        "export_netlist": "Export netlist (8 formats: kicadsexpr/kicadxml/cadstar/orcadpcb2/spice/spicemodel/pads/allegro). Params: input_file, output_file, format.",
        "export_python_bom": "Export Python BOM intermediate. Params: input_file, output_file.",
        "upgrade": "Upgrade schematic file to current format. Params: input_file, force.",
    }

    # Check if PNG export is supported by this KiCad version.
    try:
        from ..connection.cli_manager import get_kicad_version
        version = get_kicad_version() or ""
        major = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 0
        if major >= 10:
            # KiCad 10+ does not support `sch export png` in kicad-cli.
            # Hide it from the LLM to avoid presenting a non-functional tool.
            pass  # PNG intentionally omitted
        else:
            ops["export_png"] = "Export schematic to PNG. Params: input_file, output_dir, black_and_white, dpi, pages."
    except Exception:
        # If version check fails, include PNG (harmless — will error at runtime).
        ops["export_png"] = "Export schematic to PNG. Params: input_file, output_dir, black_and_white, dpi, pages."

    return ops


OPERATIONS = _build_operations()


@router("kicad_schematic", "Schematic ERC, exports (PDF/SVG/PNG/BOM/netlist), and upgrade via kicad-cli.", OPERATIONS, timeout=600)
async def kicad_schematic(
    operation: str,
    input_file: str = "",
    output_file: str = "",
    output_dir: str = "",
    black_and_white: bool = False,
    theme: str | None = None,
    pages: str | None = None,
    dpi: int | None = None,
    fields: str | None = None,
    group_by: str | None = None,
    labels: str | None = None,
    exclude_dnp: bool = False,
    field_delimiter: str = ",",
    fmt: str = "kicadsexpr",
    format: str = "kicadsexpr",
    units: str = "mm",
    severity_all: bool = True,
    severity_error: bool = False,
    severity_warning: bool = False,
    severity_exclusions: bool = False,
    exit_code_violations: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Schematic operations router."""
    if not input_file:
        return error("input_file is required")

    cli = get_cli_backend()

    if operation == "erc":
        result = cli.sch_erc(
            input_file,
            output_file=output_file,
            units=units,
            severity_all=severity_all,
            severity_error=severity_error,
            severity_warning=severity_warning,
            severity_exclusions=severity_exclusions,
            exit_code_violations=exit_code_violations,
        )
        report = result.get("report")
        summary = {}
        if isinstance(report, dict):
            violations = report.get("violations", [])
            summary = {"total_violations": len(violations), "by_type": {}}
            for v in violations:
                vtype = v.get("type", v.get("severity", "unknown"))
                summary["by_type"][vtype] = summary["by_type"].get(vtype, 0) + 1
        ran_ok = result.get("ok", False)
        payload = {
            "violations_found": result.get("violations_found", False),
            "summary": summary,
            "report": report,
        }
        if ran_ok:
            return ok(payload, message="ERC complete")
        return error("ERC failed", data=payload)

    elif operation == "export_pdf":
        return _wrap(cli.sch_export_pdf(input_file, output_file, black_and_white, theme, pages))
    elif operation == "export_svg":
        return _wrap(cli.sch_export_svg(input_file, output_dir, black_and_white, theme, pages))
    elif operation == "export_png":
        extra = []
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if dpi:
            extra += ["--dpi", str(dpi)]
        if pages:
            extra += ["--pages", pages]
        return _wrap(cli._sch_export("png", input_file, output_dir, extra))
    elif operation == "export_dxf":
        extra = []
        if black_and_white:
            extra.append("--black-and-white")
        if pages:
            extra += ["--pages", pages]
        return _wrap(cli._sch_export("dxf", input_file, output_dir, extra))
    elif operation == "export_ps":
        extra = []
        if pages:
            extra += ["--pages", pages]
        return _wrap(cli._sch_export("ps", input_file, output_dir, extra))
    elif operation == "export_hpgl":
        extra = []
        if pages:
            extra += ["--pages", pages]
        return _wrap(cli._sch_export("hpgl", input_file, output_dir, extra))
    elif operation == "export_bom":
        return _wrap(cli.sch_export_bom(input_file, output_file, fields, group_by, labels, exclude_dnp, field_delimiter))
    elif operation == "export_netlist":
        return _wrap(cli.sch_export_netlist(input_file, output_file, fmt or format))
    elif operation == "export_python_bom":
        return _wrap(cli._sch_export("python-bom", input_file, output_file))
    elif operation == "upgrade":
        return _wrap(cli.sch_upgrade(input_file, force))

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")


def _wrap(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("ok"):
        return ok({"output_file": result.get("output_file")}, message="Operation successful")
    return error(
        f"Operation failed (exit {result.get('returncode')})",
        error_detail=result.get("stderr", "")[:2000],
    )
