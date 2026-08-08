"""kicad_jobset router — execute KiCad jobsets via CLI."""

from __future__ import annotations

from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..framework import error, ok, router

OPERATIONS = {"run": "Run a KiCad jobset. Params: input_file, output, stop_on_error."}


@router("kicad_jobset", "Execute KiCad jobsets (.kicad_jobset) via kicad-cli.", OPERATIONS, timeout=600)
async def kicad_jobset(operation: str, input_file: str = "", output: str | None = None, stop_on_error: bool = False) -> dict[str, Any]:
    if not input_file:
        return error("input_file is required")
    if operation == "run":
        cli = get_cli_backend()
        r = cli.jobset_run(input_file, output, stop_on_error)
        return ok({"stdout": r.get("stdout", "")[:2000]}) if r.get("ok") else error(r.get("stderr", "")[:2000])
    return error(f"Unknown operation: {operation!r}")
