"""kicad_codegen router — generate device tree and test code from designs.

NOTE: Both operations (device_tree, test_code) are currently stub implementations
and have been disabled to avoid presenting non-functional tools to the LLM.
They will be re-enabled once full Jinja2 template-based implementations are
complete.
"""

from __future__ import annotations

from typing import Any

from ..framework import error, router

# OPERATIONS dict is empty — both operations are stubs and disabled.
OPERATIONS: dict[str, str] = {}


@router("kicad_codegen", "Generate device tree and test code from KiCad designs (currently disabled — stubs).", OPERATIONS)
async def kicad_codegen(operation: str, sch_file: str = "", mcu_family: str = "stm32", framework: str = "pytest") -> dict[str, Any]:
    # Both device_tree and test_code are stub implementations.
    # Commented out until full Jinja2 template-based implementations are ready.
    #
    # if operation == "device_tree":
    #     ...
    # elif operation == "test_code":
    #     ...
    return error(
        f"Operation '{operation}' is not available. "
        "device_tree and test_code are stub implementations that have been "
        "disabled until full implementations are complete."
    )
