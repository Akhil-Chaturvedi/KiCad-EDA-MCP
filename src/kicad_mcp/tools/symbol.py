"""kicad_symbol router — symbol SVG export, library upgrade, and specialized symbol generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..backends.library_utils_manager import run_symbol_generator, run_script, get_symbol_generators_path
from ..framework import error, ok, router

OPERATIONS = {
    # --- Existing operations ---
    "export_svg": "Export symbol(s) to SVG. Params: input_file, output_dir, symbol, black_and_white.",
    "upgrade": "Upgrade symbol library to current format. Params: input_file_or_dir.",
    # --- Specialized symbol generators ---
    "generate_stm32": "Generate STM32 symbol libraries from STM32CubeMX XML. Params: cubemx_db_dir, output_file.",
    "generate_avr": "Generate AVR DA/DB symbols from IO mux CSV. Params: output_file.",
    "generate_connector": "Generate connector symbols. Params: output_file, config.",
    "generate_resistor_network": "Generate resistor network symbols. Params: output_file, count.",
    "generate_dip_switch": "Generate DIP switch symbols. Params: output_file, count.",
    "list_stm32_families": "List available STM32 families from CubeMX database. Params: cubemx_db_dir.",
}


@router(
    "kicad_symbol",
    "Symbol SVG export, library upgrade, and specialized symbol generation (STM32, AVR, connectors, etc.).",
    OPERATIONS,
)
async def kicad_symbol(
    operation: str,
    # Existing
    input_file: str = "",
    output_dir: str = "",
    symbol: str | None = None,
    black_and_white: bool = False,
    force: bool = False,
    # Generators
    cubemx_db_dir: str = "",
    output_file: str = "",
    config: str = "{}",
    count: int = 4,
) -> dict[str, Any]:
    # --- Existing operations ---
    if operation == "export_svg":
        if not input_file:
            return error("input_file is required")
        cli = get_cli_backend()
        r = cli.sym_export_svg(input_file, output_dir, symbol, black_and_white)
        return ok({"output_dir": output_dir}) if r.get("ok") else error(r.get("stderr", "")[:1000])
    elif operation == "upgrade":
        if not input_file:
            return error("input_file is required")
        cli = get_cli_backend()
        r = cli._run(["sym", "upgrade"] + (["--force"] if force else []) + [input_file])
        return ok(message="Upgraded") if r.get("ok") else error(r.get("stderr", "")[:1000])

    # --- Specialized symbol generators ---
    elif operation == "generate_stm32":
        return _generate_stm32(cubemx_db_dir, output_file)
    elif operation == "generate_avr":
        return _generate_avr(output_file)
    elif operation == "generate_connector":
        return _generate_connector(output_file, config)
    elif operation == "generate_resistor_network":
        return _generate_resistor_network(output_file, count)
    elif operation == "generate_dip_switch":
        return _generate_dip_switch(output_file, count)
    elif operation == "list_stm32_families":
        return _list_stm32_families(cubemx_db_dir)

    return error(f"Unknown operation: {operation!r}")


# ---------------------------------------------------------------------------
# Specialized symbol generators
# ---------------------------------------------------------------------------


def _generate_stm32(cubemx_db_dir: str, output_file: str) -> dict[str, Any]:
    """Generate STM32 symbol libraries from STM32CubeMX XML files."""
    if not cubemx_db_dir:
        return error("cubemx_db_dir is required (path to STM32CubeMX db/mcu folder)")
    if not Path(cubemx_db_dir).exists():
        return error(f"CubeMX DB directory not found: {cubemx_db_dir}")
    if not output_file:
        return error("output_file is required")

    args = [cubemx_db_dir, output_file]
    try:
        result = run_symbol_generator("stm32/stm32_generator.py", args, timeout=300)
    except RuntimeError as exc:
        return error(f"Failed to generate STM32 symbols: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_file": output_file,
    })


def _generate_avr(output_file: str) -> dict[str, Any]:
    """Generate AVR DA/DB symbols from IO mux CSV data."""
    if not output_file:
        return error("output_file is required")

    args = [output_file]
    try:
        result = run_symbol_generator("avr_da_db/avr_da_db_generator.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to generate AVR symbols: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_file": output_file,
    })


def _generate_connector(output_file: str, config: str) -> dict[str, Any]:
    """Generate connector symbols."""
    if not output_file:
        return error("output_file is required")

    args = [output_file]
    try:
        result = run_symbol_generator("connector/Connector_generator.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to generate connector symbols: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_file": output_file,
    })


def _generate_resistor_network(output_file: str, count: int) -> dict[str, Any]:
    """Generate resistor network symbols."""
    if not output_file:
        return error("output_file is required")
    if count < 2 or count > 32:
        return error("count must be between 2 and 32")

    args = [str(count), output_file]
    try:
        result = run_symbol_generator("R_Network/R_Network.py", args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to generate resistor network: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_file": output_file,
        "resistor_count": count,
    })


def _generate_dip_switch(output_file: str, count: int) -> dict[str, Any]:
    """Generate DIP switch symbols."""
    if not output_file:
        return error("output_file is required")
    if count < 1 or count > 16:
        return error("count must be between 1 and 16")

    args = [str(count), output_file]
    try:
        result = run_symbol_generator("SW_DIP/SW_DIP.py", args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to generate DIP switch: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_file": output_file,
        "switch_count": count,
    })


def _list_stm32_families(cubemx_db_dir: str) -> dict[str, Any]:
    """List available STM32 families from CubeMX database."""
    if not cubemx_db_dir:
        return error("cubemx_db_dir is required")
    if not Path(cubemx_db_dir).exists():
        return error(f"CubeMX DB directory not found: {cubemx_db_dir}")

    args = [cubemx_db_dir]
    try:
        result = run_symbol_generator("stm32/stm32_list_families.py", args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to list STM32 families: {exc}")

    families = [line.strip() for line in (result["stdout"] or "").splitlines() if line.strip()]

    return ok({
        "families": families,
        "count": len(families),
        "raw_output": result["stdout"][-2000:] if result["stdout"] else "",
    })
