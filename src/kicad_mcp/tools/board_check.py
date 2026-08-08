"""
kicad_board_check router — Design Rule Check via kicad-cli (headless).

Operations: drc, autofix (future), history (future).
"""

from __future__ import annotations

import logging
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..framework import error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    "drc": "Run Design Rule Check on a PCB. Params: input_file, output_file, units, severity filters, exit_code_violations, refill_zones, save_board, schematic_parity.",
}


@router("kicad_board_check", "Run KiCad Design Rule Check (DRC) on a PCB via kicad-cli (headless).", OPERATIONS, timeout=600)
async def kicad_board_check(
    operation: str,
    input_file: str = "",
    output_file: str | None = None,
    units: str = "mm",
    severity_all: bool = True,
    severity_error: bool = False,
    severity_warning: bool = False,
    severity_exclusions: bool = False,
    exit_code_violations: bool = False,
    refill_zones: bool = False,
    save_board: bool = False,
    schematic_parity: bool = False,
    all_track_errors: bool = False,
    fmt: str = "json",
) -> dict[str, Any]:
    """DRC router."""
    if not input_file:
        return error("input_file is required")

    if operation == "drc":
        cli = get_cli_backend()
        result = cli.pcb_drc(
            input_file,
            output_file=output_file,
            units=units,
            severity_all=severity_all,
            severity_error=severity_error,
            severity_warning=severity_warning,
            severity_exclusions=severity_exclusions,
            exit_code_violations=exit_code_violations,
            refill_zones=refill_zones,
            save_board=save_board,
            schematic_parity=schematic_parity,
            all_track_errors=all_track_errors,
            fmt=fmt,
        )

        # Summarize violations if we have a JSON report
        summary = {}
        report = result.get("report")
        if isinstance(report, dict):
            violations = report.get("violations", [])
            summary = {
                "total_violations": len(violations),
                "by_type": {},
            }
            for v in violations:
                vtype = v.get("type", v.get("severity", "unknown"))
                summary["by_type"][vtype] = summary["by_type"].get(vtype, 0) + 1

        ran_ok = result.get("ok", False)
        return ok(
            {
                "violations_found": result.get("violations_found", False),
                "summary": summary,
                "report": report,
                "stdout": result.get("stdout", "")[:2000],
                "stderr": result.get("stderr", "")[:2000],
            },
            message="DRC complete" if ran_ok else "DRC reported errors",
        ) if ran_ok else error(
            "DRC failed",
            error_detail=result.get("stderr", "")[:2000],
            data={"summary": summary, "report": report, "stdout": result.get("stdout", "")[:2000]},
        )

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
