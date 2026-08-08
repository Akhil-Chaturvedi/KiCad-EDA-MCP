"""kicad_gerber router — Gerber file conversion, diff, and inspection via CLI.

NOTE: KiCad's ``kicad-cli`` does **not** ship a ``gerber``/``gerbview`` subcommand
(only ``fp, jobset, pcb, sch, sym, version``). Gerber viewing/conversion is a
GUI-only (GerbView) feature in KiCad. These operations therefore only work if a
future KiCad release adds a headless gerber CLI; otherwise we report the upstream
limitation clearly instead of failing silently.
"""

from __future__ import annotations

import subprocess
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..framework import error, ok, router

OPERATIONS = {
    "convert_png": "Convert a Gerber/Excellon file to PNG. Params: input_file, output_file, dpi.",
    "diff": "Generate a visual diff between two Gerber files. Params: file1, file2, output_file.",
    "info": "Get information about a Gerber file. Params: input_file, format, units.",
}

# Cached capability probe result: True if kicad-cli exposes a gerber subcommand.
_gerber_cli_available: bool | None = None


def _check_gerber_cli() -> bool:
    """Return True if ``kicad-cli`` has a gerber/gerbview subcommand."""
    global _gerber_cli_available
    if _gerber_cli_available is not None:
        return _gerber_cli_available
    try:
        cli_path = get_cli_backend().cli_path
        proc = subprocess.run([cli_path, "--help"], capture_output=True, text=True, timeout=10)
        help_text = (proc.stdout + proc.stderr).lower()
        _gerber_cli_available = ("gerber" in help_text) or ("gerbview" in help_text)
    except Exception:
        _gerber_cli_available = False
    return _gerber_cli_available


def _gerber_unsupported() -> dict[str, Any]:
    """Standard error for the (common) case where KiCad CLI has no gerber tool."""
    return error(
        "KiCad's kicad-cli has no gerber/gerbview subcommand on this version, so "
        "Gerber conversion/diff/inspection is unavailable headlessly. Open the file "
        "in KiCad's GerbView (GUI), or use a third-party tool such as gerbv or a "
        "Python gerber library (gerber-tools/pygerber)."
    )


@router("kicad_gerber", "Gerber file conversion, diff, and inspection via kicad-cli.", OPERATIONS)
async def kicad_gerber(operation: str, input_file: str = "", output_file: str = "", file1: str = "", file2: str = "", dpi: int = 600, fmt: str = "json", units: str = "mm") -> dict[str, Any]:
    # Upstream guard: avoid silent empty failures when the CLI lacks gerber support.
    if not _check_gerber_cli():
        return _gerber_unsupported()

    cli = get_cli_backend()
    if operation == "convert_png":
        if not input_file or not output_file:
            return error("convert_png requires input_file and output_file")
        r = cli.gerber_convert_png(input_file, output_file, dpi)
        return ok({"output_file": output_file}) if r.get("ok") else error(r.get("stderr", "")[:1000])
    elif operation == "diff":
        if not file1 or not file2:
            return error("diff requires file1 and file2")
        r = cli.gerber_diff(file1, file2, output_file or None)
        return ok({"stdout": r.get("stdout", "")[:2000]}) if r.get("ok") else error(r.get("stderr", "")[:1000])
    elif operation == "info":
        if not input_file:
            return error("info requires input_file")
        r = cli.gerber_info(input_file, fmt, units)
        return ok({"info": r.get("stdout", "")[:2000]}) if r.get("ok") else error(r.get("stderr", "")[:1000])
    return error(f"Unknown operation: {operation!r}")
