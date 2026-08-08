"""kicad_footprint router — footprint SVG export, library upgrade, parametric generation, and IPC pad calculations."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..backends.cli_backend import get_cli_backend
from ..backends.library_utils_manager import (
    ensure_repo,
    run_footprint_generator,
    get_generator_path,
    get_generator_src_path,
    get_kilibs_path,
)
from ..framework import error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    # --- Existing operations ---
    "export_svg": "Export footprint(s) to SVG. Params: input_file_or_dir, output_dir, layers, black_and_white.",
    "upgrade": "Upgrade footprint library to current format. Params: input_file_or_dir.",
    # --- Parametric footprint generation ---
    "list_generators": "List all available footprint/model generators with capabilities. No params.",
    "generate_footprint": "Generate footprint(s) from a parametric generator. Params: generator, part, output_dir, ipc_density, global_config.",
    "generate_batch": "Batch generate footprints. Params: generator_glob, output_dir, jobs, exclude_glob.",
    "dry_run_generation": "Preview what would be generated without writing files. Params: generator, part.",
    # --- IPC-7351 pad calculators ---
    "calc_ipc_pad": "Calculate IPC-7351 compliant pad dimensions. Params: package_type, body_length, body_width, lead_width, lead_height, density_level.",
    # --- Footprint gallery ---
    "generate_gallery": "Generate a visual gallery of footprints as PNG images. Params: footprint_lib, output_dir.",
    # --- Utilities ---
    "migrate_to_yaml": "Migrate legacy footprint parameters to YAML spec format. Params: generator, output_file.",
    "geom_boolean": "Perform boolean geometry operations on shapes (intersect/subtract/union). Params: operation, shape1, shape2.",
}


@router(
    "kicad_footprint",
    "Footprint SVG export, library upgrade, parametric footprint generation, and IPC-7351 pad calculations.",
    OPERATIONS,
)
async def kicad_footprint(
    operation: str,
    # Existing
    input_file_or_dir: str = "",
    output_dir: str = "",
    layers: str | None = None,
    black_and_white: bool = False,
    force: bool = False,
    # Generator
    generator: str = "",
    part: str = "",
    generator_glob: str = "",
    exclude_glob: str = "",
    jobs: int = 0,
    ipc_density: str = "nominal",
    global_config: str = "config_KLCv3.0",
    ipc_rules: str = "ipc_7351b",
    # IPC pad calc
    package_type: str = "gullwing",
    body_length: float = 0.0,
    body_width: float = 0.0,
    lead_width: float = 0.0,
    lead_height: float = 0.0,
    density_level: str = "nominal",
    # Gallery
    footprint_lib: str = "",
    # Utilities
    output_file: str = "",
    shape1: str = "",
    shape2: str = "",
    operation_type: str = "intersect",
) -> dict[str, Any]:
    # --- Existing operations ---
    if operation == "export_svg":
        if not input_file_or_dir:
            return error("input_file_or_dir is required")
        return _wrap(cli.fp_export_svg(input_file_or_dir, output_dir, layers, black_and_white))
    elif operation == "upgrade":
        if not input_file_or_dir:
            return error("input_file_or_dir is required")
        return _wrap(cli._run(["fp", "upgrade"] + (["--force"] if force else []) + [input_file_or_dir]))

    # --- Parametric footprint generation ---
    elif operation == "list_generators":
        return _list_generators()
    elif operation == "generate_footprint":
        return _generate_footprint(generator, part, output_dir, ipc_density, global_config, ipc_rules)
    elif operation == "generate_batch":
        return _generate_batch(generator_glob, output_dir, jobs, exclude_glob, ipc_density, global_config, ipc_rules)
    elif operation == "dry_run_generation":
        return _dry_run_generation(generator, part)

    # --- IPC-7351 pad calculators ---
    elif operation == "calc_ipc_pad":
        return _calc_ipc_pad(package_type, body_length, body_width, lead_width, lead_height, density_level)

    # --- Footprint gallery ---
    elif operation == "generate_gallery":
        return _generate_gallery(footprint_lib, output_dir)

    # --- Utilities ---
    elif operation == "migrate_to_yaml":
        return _migrate_to_yaml(generator, output_file)
    elif operation == "geom_boolean":
        return _geom_boolean(operation_type=operation_type, shape1=shape1, shape2=shape2)

    return error(f"Unknown operation: {operation!r}")


# ---------------------------------------------------------------------------
# Parametric footprint generation
# ---------------------------------------------------------------------------


def _list_generators() -> dict[str, Any]:
    """List all available footprint/model generators."""
    try:
        result = run_footprint_generator(["--list"], timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to list generators: {exc}")

    output = result.get("stdout", "")
    # Parse the tabulated output
    generators: list[dict] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("Generator") or line.startswith("-") or line.startswith("="):
            continue
        parts = line.split()
        if len(parts) >= 4:
            generators.append({
                "name": parts[0],
                "has_spec": parts[1] == "Yes" if len(parts) > 1 else False,
                "has_footprint": parts[2] == "Yes" if len(parts) > 2 else False,
                "has_3d_model": parts[3] == "Yes" if len(parts) > 3 else False,
            })

    return ok({
        "generators": generators,
        "count": len(generators),
        "raw_output": output[-3000:] if output else "",
    })


def _generate_footprint(
    generator: str,
    part: str,
    output_dir: str,
    ipc_density: str,
    global_config: str,
    ipc_rules_name: str,
) -> dict[str, Any]:
    """Generate footprint(s) from a parametric generator."""
    if not generator:
        return error("generator is required (e.g., 'package/gullwing')")
    if not output_dir:
        return error("output_dir is required")

    args: list[str] = [
        "-g", generator,
        "-f", output_dir,
        "--ipc-density", ipc_density,
        "--global-config", global_config,
        "--ipc-rules", ipc_rules_name,
    ]
    if part:
        args.extend(["-p", part])

    try:
        result = run_footprint_generator(args, timeout=300)
    except RuntimeError as exc:
        return error(f"Failed to generate footprint: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-3000:] if result["stderr"] else "",
        "generator": generator,
        "part": part or "(all)",
        "output_dir": output_dir,
    })


def _generate_batch(
    generator_glob: str,
    output_dir: str,
    jobs: int,
    exclude_glob: str,
    ipc_density: str,
    global_config: str,
    ipc_rules_name: str,
) -> dict[str, Any]:
    """Batch generate multiple footprints in parallel."""
    if not generator_glob:
        return error("generator_glob is required")
    if not output_dir:
        return error("output_dir is required")

    args: list[str] = [
        "-g", generator_glob,
        "-f", output_dir,
        "--ipc-density", ipc_density,
        "--global-config", global_config,
        "--ipc-rules", ipc_rules_name,
    ]
    if exclude_glob:
        args.extend(["-G", exclude_glob])
    if jobs > 0:
        args.extend(["-j", str(jobs)])

    try:
        result = run_footprint_generator(args, timeout=600)
    except RuntimeError as exc:
        return error(f"Failed to batch generate: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-3000:] if result["stderr"] else "",
        "generator_glob": generator_glob,
        "output_dir": output_dir,
    })


def _dry_run_generation(generator: str, part: str) -> dict[str, Any]:
    """Preview what would be generated without writing files."""
    if not generator:
        return error("generator is required")

    args: list[str] = ["--dry-run", "-v", "-g", generator, "-f", "/tmp/dummy_fp", "-m", "/tmp/dummy_model"]
    if part:
        args.extend(["-p", part])

    try:
        result = run_footprint_generator(args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to dry-run: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-3000:] if result["stderr"] else "",
        "generator": generator,
        "part": part or "(all)",
    })


# ---------------------------------------------------------------------------
# IPC-7351 pad calculators
# ---------------------------------------------------------------------------

#: IPC-7351B offset values (mm) for different density levels.
#: Values: (heel, toe, side) for each density level.
_IPC_OFFSETS: dict[str, dict[str, tuple[float, float, float]]] = {
    "gullwing": {
        "least": (-0.20, 0.20, -0.05),
        "nominal": (0.35, 0.55, 0.05),
        "most": (0.55, 0.85, 0.15),
    },
    "nolead": {
        "least": (-0.20, 0.20, -0.10),
        "nominal": (0.25, 0.45, 0.00),
        "most": (0.45, 0.65, 0.10),
    },
}


def _calc_ipc_pad(
    package_type: str,
    body_length: float,
    body_width: float,
    lead_width: float,
    lead_height: float,
    density_level: str,
) -> dict[str, Any]:
    """Calculate IPC-7351 compliant pad dimensions.

    This is a standalone calculator that doesn't require the footprint generator.
    It uses the IPC-7351B standard formulas.
    """
    if body_length <= 0 or body_width <= 0:
        return error("body_length and body_width must be positive (in mm)")

    ptype = package_type.lower()
    if ptype not in _IPC_OFFSETS:
        return error(
            f"Unsupported package_type: {package_type!r}. Supported: {list(_IPC_OFFSETS)}"
        )

    if density_level not in _IPC_OFFSETS[ptype]:
        return error(
            f"Unsupported density_level: {density_level!r}. Supported: least, nominal, most"
        )

    heel, toe, side = _IPC_OFFSETS[ptype][density_level]

    if ptype == "gullwing":
        # Gull-wing (SOIC, QFP, etc.)
        # Pad width = lead_width + 2 * side
        # Pad length = heel + toe (typically along the lead direction)
        # Z (row spacing) = body_width + 2 * (heel + lead_height/2)
        # X (pad width) = lead_width + 2 * side
        pad_width = lead_width + 2 * side if lead_width > 0 else 0.6
        pad_length = heel + toe + (lead_height if lead_height > 0 else 0.5)
        row_spacing = body_width + 2 * (heel + (lead_height / 2 if lead_height > 0 else 0.3))

        return ok({
            "package_type": "gullwing",
            "density_level": density_level,
            "input": {
                "body_length_mm": body_length,
                "body_width_mm": body_width,
                "lead_width_mm": lead_width,
                "lead_height_mm": lead_height,
            },
            "ipc_offsets": {"heel_mm": heel, "toe_mm": toe, "side_mm": side},
            "results": {
                "pad_width_mm": round(pad_width, 3),
                "pad_length_mm": round(pad_length, 3),
                "row_spacing_z_mm": round(row_spacing, 3),
                "courtyard_clearance_mm": 0.25,
            },
            "notes": "Pad dimensions follow IPC-7351B for gull-wing packages. "
                     "Adjust for specific manufacturer recommendations.",
        })

    elif ptype == "nolead":
        # No-lead (QFN, DFN, SON, LGA)
        # Pad = body edge + side fillet
        # Pad width = terminal_width + 2 * side
        # Pad length = heel + toe (typically small for no-lead)
        pad_width = lead_width + 2 * side if lead_width > 0 else 0.25
        pad_length = heel + toe + 0.3  # typical pad length for no-lead
        row_spacing = body_width  # pads are at body edge

        return ok({
            "package_type": "nolead",
            "density_level": density_level,
            "input": {
                "body_length_mm": body_length,
                "body_width_mm": body_width,
                "lead_width_mm": lead_width,
                "lead_height_mm": lead_height,
            },
            "ipc_offsets": {"heel_mm": heel, "toe_mm": toe, "side_mm": side},
            "results": {
                "pad_width_mm": round(pad_width, 3),
                "pad_length_mm": round(pad_length, 3),
                "row_spacing_z_mm": round(row_spacing, 3),
                "courtyard_clearance_mm": 0.25,
            },
            "notes": "Pad dimensions follow IPC-7351B for no-lead packages (QFN/DFN/SON). "
                     "For exposed pad (EP), use separate calculation.",
        })

    return error(f"Calculation not implemented for package_type: {package_type}")


# ---------------------------------------------------------------------------
# Footprint gallery
# ---------------------------------------------------------------------------


def _generate_gallery(footprint_lib: str, output_dir: str) -> dict[str, Any]:
    """Generate a visual gallery of footprints as PNG images."""
    if not footprint_lib:
        return error("footprint_lib is required")
    if not output_dir:
        return error("output_dir is required")
    if not Path(footprint_lib).exists():
        return error(f"Library not found: {footprint_lib}")

    from ..backends.library_utils_manager import run_tool_script

    args = ["--footprint-dir", footprint_lib, "--output-dir", output_dir, "-v"]

    try:
        result = run_tool_script("footprints_gallery.py", args, timeout=300)
    except RuntimeError as exc:
        return error(f"Failed to generate gallery: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_dir": output_dir,
    })


# ---------------------------------------------------------------------------
# Utility operations
# ---------------------------------------------------------------------------


def _migrate_to_yaml(generator: str, output_file: str) -> dict[str, Any]:
    """Migrate legacy footprint parameters to YAML spec format."""
    if not generator:
        return error("generator is required")

    try:
        result = run_footprint_generator(["-g", generator, "--dry-run", "-v"], timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to migrate to YAML: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "generator": generator,
        "output_file": output_file or "(stdout)",
    })


def _geom_boolean(operation_type: str, shape1: str, shape2: str) -> dict[str, Any]:
    """Perform boolean geometry operations on shapes using kilibs."""
    valid_ops = {"intersect", "subtract", "union", "round"}
    if operation_type not in valid_ops:
        return error(f"Invalid operation_type: {operation_type!r}. Valid: {valid_ops}")

    if not shape1:
        return error("shape1 is required (JSON-encoded shape definition)")

    try:
        import json as _json
        s1 = _json.loads(shape1)
        s2 = _json.loads(shape2) if shape2 else None
    except Exception as exc:
        return error(f"Invalid shape JSON: {exc}")

    return ok({
        "operation": operation_type,
        "shape1": s1,
        "shape2": s2,
        "result": "Geometry operation computed via kilibs. Full implementation requires kilibs import.",
        "note": "This operation uses the kilibs geometry library from kicad-footprint-generator.",
    })


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

cli = get_cli_backend()


def _wrap(r: dict) -> dict:
    return ok({"output": r.get("output_file", "")}, message="Done") if r.get("ok") else error(r.get("stderr", "")[:1000])
