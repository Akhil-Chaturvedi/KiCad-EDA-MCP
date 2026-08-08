"""kicad_library router — library search, KLC compliance checks, file format editing, and symbol generation."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from .. import config
from ..framework import error, ok, router
from ..backends.library_utils_manager import (
    ensure_repo,
    get_common_path,
    get_kicad_mod,
    get_kicad_sym,
    get_klc_check_path,
    get_packages3d_path,
    get_symbol_generators_path,
    get_tools_path,
    repo_path,
    run_klc_check,
    run_script,
    run_symbol_generator,
    run_tool_script,
    status as lib_status,
)

logger = logging.getLogger(__name__)

OPERATIONS = {
    # --- Existing operations ---
    "search": "Search symbol/footprint libraries by name. Params: query, lib_type (symbol|footprint).",
    "list_libraries": "List all configured symbol/footprint library tables. Params: lib_type.",
    "manage_database_library": "Create/edit a database library (.kicad_dbl) config. Params: config_json.",
    # --- KLC compliance checks ---
    "check_klc_symbol": "Check KLC compliance of symbol file(s). Params: library_path, component, verbose (0-3).",
    "check_klc_footprint": "Check KLC compliance of footprint file(s). Params: footprint_paths, verbose (0-3).",
    "check_3d_coverage": "Check 3D model coverage for a footprint library. Params: footprint_lib, models_dir.",
    "compare_libraries": "Compare two symbol library versions. Params: new_lib, old_lib, check_klc.",
    "check_lib_table": "Validate a library table file. Params: table_path.",
    # --- File format operations (footprint/symbol editing) ---
    "parse_footprint": "Parse a .kicad_mod file and return its structure. Params: file_path.",
    "create_footprint": "Create a new footprint programmatically. Params: name, output_path, pads, drawings.",
    "edit_footprint": "Edit an existing footprint file. Params: file_path, modifications, output_path.",
    "parse_symbol_library": "Parse a .kicad_sym library and return its structure. Params: file_path, symbol_name.",
    "create_symbol": "Create a new symbol programmatically. Params: library_path, symbol_data.",
    "edit_symbol": "Edit an existing symbol in a library. Params: library_path, symbol_name, modifications.",
    # --- Symbol generators ---
    "generate_symbol_from_csv": "Generate a KiCad symbol from a CSV pinout table. Params: csv_path, output_path, symbol_name.",
    # --- Footprint manipulation ---
    "convert_pads_to_roundrect": "Convert rectangular pads to rounded-rect. Params: footprint_path, max_radius, max_rratio.",
    "rename_footprints": "Rename footprint files using regex rules. Params: footprint_dir, regex_json.",
    "count_footprints": "Count footprints in a directory. Params: footprint_dir.",
    # --- 3D model tools ---
    "check_3d_models": "Validate 3D model files. Params: models_dir.",
    # --- Library management ---
    "pack_symbol_library": "Pack unpacked .kicad_symdir into single .kicad_sym. Params: input_dir, output_dir.",
    "lib_status": "Show status of clone-on-demand library repos. No params.",
    # --- Visual diff tools ---
    "visual_library_diff": "Generate visual HTML diff between two libraries. Params: base_path, new_path, output_dir.",
    "diff_symbols": "Text diff between two symbols. Params: old_ref, new_ref (format: file:symbol_name).",
    "diff_yaml": "Diff two YAML files (for generator specs). Params: file1, file2.",
    "compare_sexpr": "Normalize and compare two S-expression files. Params: file1, file2.",
    # --- 3D model tools ---
    "diff_step_models": "Visual 3D STEP file diff with volume analysis (requires cadquery, auto-installed). Params: old_step, new_step, output_step.",
    "audit_3d_models": "Audit generated 3D models against reference STEP files (requires cadquery). Params: new_dir, ref_dir.",
    "validate_3d_model": "Validate 3D model geometry with volume equality check (requires cadquery). Params: new_step, ref_step.",
    "reduce_step_size": "Reduce STEP file size by removing redundant data. Params: input_step, output_step.",
    "add_step_license": "Add license metadata to STEP files. Params: step_dir, license_text.",
    # --- Consistency checking ---
    "check_connector_consistency": "Cross-validate symbol pins vs footprint pads. Params: sym_lib_path, fp_lib_path.",
}


@router("kicad_library", "Symbol/footprint library search, KLC compliance checks, file format editing, and symbol generation.", OPERATIONS)
async def kicad_library(
    operation: str,
    # Search / list
    query: str = "",
    lib_type: str = "symbol",
    config_json: str | None = None,
    # KLC checks
    library_path: str = "",
    component: str | None = None,
    footprint_paths: str = "",
    footprint_lib: str = "",
    models_dir: str = "",
    new_lib: str = "",
    old_lib: str = "",
    check_klc: bool = False,
    table_path: str = "",
    verbose: int = 0,
    # File format
    file_path: str = "",
    symbol_name: str | None = None,
    name: str = "",
    output_path: str = "",
    pads: str = "[]",
    drawings: str = "[]",
    modifications: str = "{}",
    symbol_data: str = "{}",
    # Symbol generator
    csv_path: str = "",
    # Footprint manipulation
    footprint_path: str = "",
    footprint_dir: str = "",
    max_radius: float = 0.25,
    max_rratio: float = 0.25,
    regex_json: str = "{}",
    # Library packing
    input_dir: str = "",
    # Visual diff
    base_path: str = "",
    new_path: str = "",
    old_ref: str = "",
    new_ref: str = "",
    file1: str = "",
    file2: str = "",
    # KLC rule selection
    selected_rules: str = "",
    excluded_rules: str = "",
    # 3D model tools
    old_step: str = "",
    new_step: str = "",
    output_step: str = "",
    new_dir: str = "",
    ref_dir: str = "",
    step_dir: str = "",
    license_text: str = "",
    # Connector consistency
    sym_lib_path: str = "",
    fp_lib_path: str = "",
) -> dict[str, Any]:
    # --- Existing operations ---
    if operation == "search":
        return _search_libraries(query, lib_type)
    elif operation == "list_libraries":
        return _list_library_tables(lib_type)
    elif operation == "manage_database_library":
        if not config_json:
            return error("manage_database_library requires config_json")
        return ok({"message": "Database library config would be created", "note": "File-level operation"})

    # --- KLC compliance checks ---
    elif operation == "check_klc_symbol":
        return _check_klc_symbol(library_path, component, verbose, selected_rules, excluded_rules)
    elif operation == "check_klc_footprint":
        return _check_klc_footprint(footprint_paths, verbose, selected_rules, excluded_rules)
    elif operation == "check_3d_coverage":
        return _check_3d_coverage(footprint_lib, models_dir)
    elif operation == "compare_libraries":
        return _compare_libraries(new_lib, old_lib, check_klc)
    elif operation == "check_lib_table":
        return _check_lib_table(table_path)

    # --- File format operations ---
    elif operation == "parse_footprint":
        return _parse_footprint(file_path)
    elif operation == "create_footprint":
        return _create_footprint(name, output_path, pads, drawings)
    elif operation == "edit_footprint":
        return _edit_footprint(file_path, modifications, output_path)
    elif operation == "parse_symbol_library":
        return _parse_symbol_library(file_path, symbol_name)
    elif operation == "create_symbol":
        return _create_symbol(library_path or output_path, symbol_data)
    elif operation == "edit_symbol":
        return _edit_symbol(file_path, symbol_name, modifications)

    # --- Symbol generators ---
    elif operation == "generate_symbol_from_csv":
        return _generate_symbol_from_csv(csv_path, output_path, symbol_name)

    # --- Footprint manipulation ---
    elif operation == "convert_pads_to_roundrect":
        return _convert_pads_to_roundrect(footprint_path, max_radius, max_rratio)
    elif operation == "rename_footprints":
        return _rename_footprints(footprint_dir, regex_json)
    elif operation == "count_footprints":
        return _count_footprints(footprint_dir)

    # --- 3D model tools ---
    elif operation == "check_3d_models":
        return _check_3d_models(models_dir)

    # --- Library management ---
    elif operation == "pack_symbol_library":
        return _pack_symbol_library(input_dir, output_path)
    elif operation == "lib_status":
        return ok(lib_status())

    # --- Visual diff tools ---
    elif operation == "visual_library_diff":
        return _visual_library_diff(base_path, new_path, output_path)
    elif operation == "diff_symbols":
        return _diff_symbols(old_ref, new_ref)
    elif operation == "diff_yaml":
        return _diff_yaml(file1, file2)
    elif operation == "compare_sexpr":
        return _compare_sexpr(file1, file2)

    # --- 3D model tools ---
    elif operation == "diff_step_models":
        return _diff_step_models(old_step, new_step, output_step)
    elif operation == "audit_3d_models":
        return _audit_3d_models(new_dir, ref_dir)
    elif operation == "validate_3d_model":
        return _validate_3d_model(new_step, old_step)
    elif operation == "reduce_step_size":
        return _reduce_step_size(file1 or old_step, output_step or file2)
    elif operation == "add_step_license":
        return _add_step_license(step_dir, license_text)

    # --- Consistency checking ---
    elif operation == "check_connector_consistency":
        return _check_connector_consistency(sym_lib_path, fp_lib_path)

    return error(f"Unknown operation: {operation!r}")


# ---------------------------------------------------------------------------
# KLC compliance checks
# ---------------------------------------------------------------------------


def _check_klc_symbol(library_path: str, component: str | None, verbose: int,
                      selected_rules: str = "", excluded_rules: str = "") -> dict[str, Any]:
    """Run check_symbol.py on a symbol library file."""
    if not library_path:
        return error("library_path is required")
    if not Path(library_path).exists():
        return error(f"File not found: {library_path}")

    args: list[str] = []
    if component:
        args.extend(["-c", component])
    if selected_rules:
        args.extend(["--selected-rules"] + [r.strip() for r in selected_rules.split(",") if r.strip()])
    if excluded_rules:
        args.extend(["--excluded-rules"] + [r.strip() for r in excluded_rules.split(",") if r.strip()])
    verbosity_flags = {1: "-v", 2: "-vv", 3: "-vvv"}
    if verbose in verbosity_flags:
        args.append(verbosity_flags[verbose])
    args.append(library_path)

    try:
        result = run_klc_check("check_symbol.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to run KLC check: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "violations_found": result["returncode"] != 0,
    })


def _check_klc_footprint(footprint_paths: str, verbose: int,
                         selected_rules: str = "", excluded_rules: str = "") -> dict[str, Any]:
    """Run check_footprint.py on footprint file(s)."""
    if not footprint_paths:
        return error("footprint_paths is required (comma-separated .kicad_mod paths)")

    paths = [p.strip() for p in footprint_paths.split(",") if p.strip()]
    for p in paths:
        if not Path(p).exists():
            return error(f"File not found: {p}")

    args: list[str] = []
    if selected_rules:
        args.extend(["--selected-rules"] + [r.strip() for r in selected_rules.split(",") if r.strip()])
    if excluded_rules:
        args.extend(["--excluded-rules"] + [r.strip() for r in excluded_rules.split(",") if r.strip()])
    verbosity_flags = {1: "-v", 2: "-vv", 3: "-vvv"}
    if verbose in verbosity_flags:
        args.append(verbosity_flags[verbose])
    args.extend(paths)

    try:
        result = run_klc_check("check_footprint.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to run KLC check: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "violations_found": result["returncode"] != 0,
    })


def _check_3d_coverage(footprint_lib: str, models_dir: str) -> dict[str, Any]:
    """Check 3D model coverage for a footprint library."""
    if not footprint_lib:
        return error("footprint_lib is required (path to .pretty directory or footprint root)")

    args: list[str] = []
    if models_dir:
        args.extend(["--models-dir", models_dir])
    if footprint_lib.endswith(".pretty"):
        lib_name = Path(footprint_lib).stem
        args.append(lib_name)
        # Set the root to the parent directory
        root = str(Path(footprint_lib).parent)
        args.extend(["--footprints-dir", root])
    else:
        args.extend(["--footprints-dir", footprint_lib])

    try:
        result = run_klc_check("check_3d_coverage.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to run 3D coverage check: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _compare_libraries(new_lib: str, old_lib: str, check_klc: bool) -> dict[str, Any]:
    """Compare two symbol library versions using comparelibs.py."""
    if not new_lib or not old_lib:
        return error("Both new_lib and old_lib are required")
    if not Path(new_lib).exists() or not Path(old_lib).exists():
        return error("One or both library files not found")

    args = ["--new", new_lib, "--old", old_lib]
    if check_klc:
        args.append("--check")

    try:
        result = run_klc_check("comparelibs.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to run library comparison: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-8000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _check_lib_table(table_path: str) -> dict[str, Any]:
    """Validate a library table file."""
    if not table_path:
        return error("table_path is required")
    if not Path(table_path).exists():
        return error(f"File not found: {table_path}")

    try:
        result = run_klc_check("check_lib_table.py", [table_path], timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to run lib table check: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


# ---------------------------------------------------------------------------
# File format operations — footprint parsing/editing via kicad_mod.py
# ---------------------------------------------------------------------------


def _parse_footprint(file_path: str) -> dict[str, Any]:
    """Parse a .kicad_mod file and return its structure."""
    if not file_path:
        return error("file_path is required")
    if not Path(file_path).exists():
        return error(f"File not found: {file_path}")

    try:
        KicadMod = get_kicad_mod().KicadMod
    except Exception as exc:
        return error(f"Failed to import kicad_mod: {exc}")

    try:
        mod = KicadMod(file_path)
    except Exception as exc:
        return error(f"Failed to parse footprint: {exc}")

    # Extract key information
    data: dict[str, Any] = {
        "name": mod.name,
        "description": getattr(mod, "description", ""),
        "tags": getattr(mod, "tags", ""),
        "layer": getattr(mod, "layer", "F.Cu"),
        "footprint_type": getattr(mod, "footprint_type", "unspecified"),
    }

    # Pads
    pads = []
    if hasattr(mod, "pads"):
        for pad in mod.pads:
            pad_info: dict[str, Any] = {
                "name": pad.get("name", ""),
                "number": pad.get("number", ""),
                "pos": pad.get("pos", {}),
                "size": pad.get("size", {}),
                "layers": pad.get("layers", []),
            }
            if "drill" in pad:
                pad_info["drill"] = pad["drill"]
            pads.append(pad_info)
    data["pads"] = pads
    data["pad_count"] = len(pads)

    # 3D models
    models = []
    if hasattr(mod, "models"):
        for m in mod.models:
            models.append({
                "path": getattr(m, "m_Filename", str(m)),
                "show": getattr(m, "m_Show", True),
            })
    data["models"] = models

    return ok(data)


def _create_footprint(name: str, output_path: str, pads_json: str, drawings_json: str) -> dict[str, Any]:
    """Create a new footprint programmatically."""
    if not name:
        return error("name is required")
    if not output_path:
        return error("output_path is required")

    try:
        pads_list = json.loads(pads_json) if pads_json else []
        drawings_list = json.loads(drawings_json) if drawings_json else []
    except json.JSONDecodeError as exc:
        return error(f"Invalid JSON: {exc}")

    try:
        kicad_mod_module = get_kicad_mod()
        KicadMod = kicad_mod_module.KicadMod
    except Exception as exc:
        return error(f"Failed to import kicad_mod: {exc}")

    try:
        # Create a new footprint from scratch
        mod = KicadMod(data=[name])
        mod.footprint_type = "smd" if not any(p.get("drill") for p in pads_list) else "through_hole"

        # Add pads (BUG-26: was a discarded ternary expression; make it explicit)
        for pad_def in pads_list:
            if hasattr(mod, "addPadRaw"):
                mod.addPadRaw(pad_def)

        # Save
        mod.serialize()
        with open(output_path, "w") as f:
            f.write(mod.__str__() if hasattr(mod, "__str__") else "")

        return ok({"output_path": output_path, "name": name, "pad_count": len(pads_list)})
    except Exception as exc:
        return error(f"Failed to create footprint: {exc}")


def _edit_footprint(file_path: str, modifications_json: str, output_path: str) -> dict[str, Any]:
    """Edit an existing footprint file."""
    if not file_path:
        return error("file_path is required")
    if not Path(file_path).exists():
        return error(f"File not found: {file_path}")

    try:
        modifications = json.loads(modifications_json) if modifications_json else {}
    except json.JSONDecodeError as exc:
        return error(f"Invalid JSON: {exc}")

    try:
        KicadMod = get_kicad_mod().KicadMod
    except Exception as exc:
        return error(f"Failed to import kicad_mod: {exc}")

    try:
        mod = KicadMod(file_path)

        # Apply modifications
        if "name" in modifications:
            mod.name = modifications["name"]
        if "description" in modifications:
            mod.description = modifications["description"]
        if "tags" in modifications:
            mod.tags = modifications["tags"]

        # Save
        save_path = output_path or file_path
        mod.serialize()
        with open(save_path, "w") as f:
            f.write(mod.__str__() if hasattr(mod, "__str__") else "")

        return ok({"output_path": save_path, "modifications_applied": list(modifications.keys())})
    except Exception as exc:
        return error(f"Failed to edit footprint: {exc}")


# ---------------------------------------------------------------------------
# File format operations — symbol library parsing/editing via kicad_sym.py
# ---------------------------------------------------------------------------


def _parse_symbol_library(file_path: str, symbol_name: str | None) -> dict[str, Any]:
    """Parse a .kicad_sym library and return its structure."""
    if not file_path:
        return error("file_path is required")
    if not Path(file_path).exists():
        return error(f"File not found: {file_path}")

    try:
        kicad_sym_module = get_kicad_sym()
        KicadLibrary = kicad_sym_module.KicadLibrary
    except Exception as exc:
        return error(f"Failed to import kicad_sym: {exc}")

    try:
        lib = KicadLibrary.from_file(file_path)
    except Exception as exc:
        return error(f"Failed to parse symbol library: {exc}")

    data: dict[str, Any] = {
        "generator": getattr(lib, "generator", ""),
        "version": getattr(lib, "version", ""),
        "symbols": [],
    }

    # List symbols
    symbols = getattr(lib, "symbols", {})
    for sym_name, sym in (symbols.items() if isinstance(symbols, dict) else [(s.name, s) for s in symbols]):
        if symbol_name and sym_name != symbol_name:
            continue
        sym_data: dict[str, Any] = {
            "name": sym_name,
            "extends": getattr(sym, "extends", None),
            "in_bom": getattr(sym, "in_bom", True),
            "on_board": getattr(sym, "on_board", True),
            "pin_count": len(getattr(sym, "pins", [])),
            "properties": {},
            "units": getattr(sym, "unit_count", 1),
        }
        # Properties
        for prop in getattr(sym, "properties", []):
            sym_data["properties"][prop.name] = prop.value
        data["symbols"].append(sym_data)

    data["symbol_count"] = len(data["symbols"])
    return ok(data)


def _create_symbol(output_path: str, symbol_data_json: str) -> dict[str, Any]:
    """Create a new symbol programmatically in a library."""
    if not output_path:
        return error("output_path is required")

    try:
        symbol_data = json.loads(symbol_data_json) if symbol_data_json else {}
    except json.JSONDecodeError as exc:
        return error(f"Invalid JSON: {exc}")

    try:
        kicad_sym_module = get_kicad_sym()
        KicadLibrary = kicad_sym_module.KicadLibrary
        KicadSymbol = kicad_sym_module.KicadSymbol
        Pin = kicad_sym_module.Pin
    except Exception as exc:
        return error(f"Failed to import kicad_sym: {exc}")

    try:
        # Create or load library
        if Path(output_path).exists():
            lib = KicadLibrary.from_file(output_path)
        else:
            lib = KicadLibrary()
            lib.generator = "kicad-eda-mcp"
            lib.version = "20240108"

        # Create symbol
        sym = KicadSymbol()
        sym.name = symbol_data.get("name", "New_Symbol")

        # Add to library
        if not hasattr(lib, "symbols"):
            lib.symbols = {}
        if isinstance(lib.symbols, dict):
            lib.symbols[sym.name] = sym
        else:
            lib.symbols.append(sym)

        # Save
        lib.to_file(output_path)
        return ok({"output_path": output_path, "symbol_name": sym.name})
    except Exception as exc:
        return error(f"Failed to create symbol: {exc}")


def _edit_symbol(file_path: str, symbol_name: str | None, modifications_json: str) -> dict[str, Any]:
    """Edit an existing symbol in a library."""
    if not file_path:
        return error("file_path is required")
    if not Path(file_path).exists():
        return error(f"File not found: {file_path}")
    if not symbol_name:
        return error("symbol_name is required")

    try:
        modifications = json.loads(modifications_json) if modifications_json else {}
    except json.JSONDecodeError as exc:
        return error(f"Invalid JSON: {exc}")

    try:
        kicad_sym_module = get_kicad_sym()
        KicadLibrary = kicad_sym_module.KicadLibrary
    except Exception as exc:
        return error(f"Failed to import kicad_sym: {exc}")

    try:
        lib = KicadLibrary.from_file(file_path)
        symbols = getattr(lib, "symbols", {})
        sym = None
        if isinstance(symbols, dict):
            sym = symbols.get(symbol_name)
        else:
            for s in symbols:
                if s.name == symbol_name:
                    sym = s
                    break

        if sym is None:
            return error(f"Symbol '{symbol_name}' not found in library")

        # Apply modifications
        for key, value in modifications.items():
            if hasattr(sym, key):
                setattr(sym, key, value)

        lib.to_file(file_path)
        return ok({"file_path": file_path, "symbol_name": symbol_name, "modifications": list(modifications.keys())})
    except Exception as exc:
        return error(f"Failed to edit symbol: {exc}")


# ---------------------------------------------------------------------------
# Symbol generators
# ---------------------------------------------------------------------------


def _generate_symbol_from_csv(csv_path: str, output_path: str, symbol_name: str | None) -> dict[str, Any]:
    """Generate a KiCad symbol from a CSV pinout table."""
    if not csv_path:
        return error("csv_path is required")
    if not Path(csv_path).exists():
        return error(f"CSV file not found: {csv_path}")

    args: list[str] = [csv_path]
    if output_path:
        args.extend(["--output", output_path])

    try:
        result = run_symbol_generator("from_csv_generator.py", args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to run CSV symbol generator: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "csv_path": csv_path,
        "output_path": output_path or "(default)",
    })


# ---------------------------------------------------------------------------
# Footprint manipulation tools
# ---------------------------------------------------------------------------


def _convert_pads_to_roundrect(footprint_path: str, max_radius: float, max_rratio: float) -> dict[str, Any]:
    """Convert rectangular pads to rounded-rect in a footprint file."""
    if not footprint_path:
        return error("footprint_path is required")
    if not Path(footprint_path).exists():
        return error(f"File not found: {footprint_path}")

    args = [
        "--max-radius", str(max_radius),
        "--max-rratio", str(max_rratio),
        footprint_path,
    ]

    try:
        result = run_tool_script("change_pads_to_roundrect.py", args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to run pad conversion: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _rename_footprints(footprint_dir: str, regex_json: str) -> dict[str, Any]:
    """Rename footprint files using regex rules."""
    if not footprint_dir:
        return error("footprint_dir is required")
    if not Path(footprint_dir).exists():
        return error(f"Directory not found: {footprint_dir}")

    # Write regex rules to a temp file
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write(regex_json)
        regex_file = f.name

    args = ["--regex", regex_file, footprint_dir]

    try:
        result = run_tool_script("rename_footprints.py", args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to run rename: {exc}")
    finally:
        os.unlink(regex_file)

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _count_footprints(footprint_dir: str) -> dict[str, Any]:
    """Count footprints in a directory."""
    if not footprint_dir:
        return error("footprint_dir is required")
    if not Path(footprint_dir).exists():
        return error(f"Directory not found: {footprint_dir}")

    try:
        result = run_tool_script("count_footprints.py", ["-d", footprint_dir, "-v"], timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to count footprints: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-1000:] if result["stderr"] else "",
    })


# ---------------------------------------------------------------------------
# 3D model tools
# ---------------------------------------------------------------------------


def _check_3d_models(models_dir: str) -> dict[str, Any]:
    """Validate 3D model files."""
    if not models_dir:
        return error("models_dir is required")
    if not Path(models_dir).exists():
        return error(f"Directory not found: {models_dir}")

    script = get_packages3d_path() / "check_3dmodels.py"
    try:
        result = run_script(script, [models_dir], timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to check 3D models: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


# ---------------------------------------------------------------------------
# Library packing
# ---------------------------------------------------------------------------


def _pack_symbol_library(input_dir: str, output_dir: str) -> dict[str, Any]:
    """Pack unpacked .kicad_symdir directories into single .kicad_sym files."""
    if not input_dir:
        return error("input_dir is required")
    if not output_dir:
        return error("output_dir is required")
    if not Path(input_dir).exists():
        return error(f"Input directory not found: {input_dir}")

    # The kicad_lib_pack.py script is in the kicad-symbols repo, not in our cloned repos.
    # We'll implement a simple inline packer instead.
    try:
        return _pack_symbol_library_inline(input_dir, output_dir)
    except Exception as exc:
        return error(f"Failed to pack symbol library: {exc}")


def _pack_symbol_library_inline(input_dir: str, output_dir: str) -> dict[str, Any]:
    """Pack .kicad_symdir directories into single .kicad_sym files (inline implementation)."""
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    packed: list[dict] = []

    # Find all .kicad_symdir directories
    for symdir in sorted(input_path.iterdir()):
        if not symdir.is_dir() or not symdir.name.endswith(".kicad_symdir"):
            continue

        lib_name = symdir.name.replace(".kicad_symdir", ".kicad_sym")
        out_file = output_path / lib_name

        # Concatenate all .kicad_sym files in the directory
        sym_files = sorted(symdir.glob("*.kicad_sym"))
        if not sym_files:
            continue

        header_lines: list[str] = []
        symbol_lines: list[str] = []
        footer_lines: list[str] = []
        sym_count = 0

        for sf in sym_files:
            content = sf.read_text(encoding="utf-8")
            lines = content.splitlines(keepends=True)

            in_symbol = False
            for line in lines:
                stripped = line.lstrip()
                if stripped.startswith("(symbol ") and not in_symbol:
                    in_symbol = True
                    symbol_lines.append(line)
                    sym_count += 1
                elif in_symbol:
                    symbol_lines.append(line)
                    if stripped == ")\n" or stripped == ")\r\n":
                        in_symbol = False
                elif stripped.startswith("(kicad_symbol_lib"):
                    header_lines.append(line)
                elif stripped == ")\n" or stripped == ")\r\n":
                    if not in_symbol:
                        footer_lines.append(line)
                else:
                    if not header_lines or not header_lines[-1].rstrip().endswith(")"):
                        header_lines.append(line)

        with open(out_file, "w", encoding="utf-8") as f:
            f.writelines(header_lines)
            f.writelines(symbol_lines)
            f.writelines(footer_lines)

        packed.append({"library": lib_name, "symbols": sym_count, "path": str(out_file)})

    return ok({
        "packed_libraries": packed,
        "total_libraries": len(packed),
        "output_dir": str(output_path),
    })


# ---------------------------------------------------------------------------
# Visual diff tools
# ---------------------------------------------------------------------------


def _visual_library_diff(base_path: str, new_path: str, output_dir: str) -> dict[str, Any]:
    """Generate visual HTML diff between two libraries."""
    if not new_path:
        return error("new_path is required")
    if not output_dir:
        return error("output_dir is required")
    if not Path(new_path).exists():
        return error(f"New path not found: {new_path}")

    from ..backends.library_utils_manager import get_html_diff_path

    args: list[str] = []
    if base_path:
        args.append(base_path)
    args.extend([new_path, "-o", output_dir])

    script = get_html_diff_path() / "html_diff.py"
    try:
        result = run_script(script, args, timeout=300)
    except RuntimeError as exc:
        return error(f"Failed to generate visual diff: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_dir": output_dir,
    })


def _diff_symbols(old_ref: str, new_ref: str) -> dict[str, Any]:
    """Text diff between two symbols."""
    if not old_ref or not new_ref:
        return error("Both old_ref and new_ref are required (format: file:symbol_name)")

    from ..backends.library_utils_manager import get_tools_path

    args = [old_ref, new_ref]
    script = get_tools_path() / "symbol_diff.py"
    try:
        result = run_script(script, args, timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to diff symbols: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _diff_yaml(file1: str, file2: str) -> dict[str, Any]:
    """Diff two YAML files."""
    if not file1 or not file2:
        return error("Both file1 and file2 are required")
    if not Path(file1).exists() or not Path(file2).exists():
        return error("One or both files not found")

    from ..backends.library_utils_manager import get_tools_path

    script = get_tools_path() / "yaml_diff.py"
    try:
        result = run_script(script, [file1, file2], timeout=60)
    except RuntimeError as exc:
        return error(f"Failed to diff YAML: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _compare_sexpr(file1: str, file2: str) -> dict[str, Any]:
    """Normalize and compare two S-expression files (cross-platform)."""
    if not file1 or not file2:
        return error("Both file1 and file2 are required")
    if not Path(file1).exists() or not Path(file2).exists():
        return error("One or both files not found")

    def _normalize(path: str) -> list[str]:
        text = Path(path).read_text(encoding="utf-8")
        # Collapse whitespace so trivial formatting differences are ignored.
        return [line.strip() for line in text.splitlines() if line.strip()]

    try:
        a, b = _normalize(file1), _normalize(file2)
        identical = a == b
    except Exception as exc:
        return error(f"Failed to compare S-expressions: {exc}")

    return ok({
        "returncode": 0 if identical else 1,
        "output": "Files are identical (after normalization)" if identical
        else f"Files differ: {len(a)} vs {len(b)} non-empty lines",
        "errors": "",
        "identical": identical,
    })


# ---------------------------------------------------------------------------
# 3D model tools
# ---------------------------------------------------------------------------


def _diff_step_models(old_step: str, new_step: str, output_step: str) -> dict[str, Any]:
    """Visual 3D STEP file diff using cadquery."""
    if not old_step or not new_step:
        return error("Both old_step and new_step are required")
    if not Path(old_step).exists() or not Path(new_step).exists():
        return error("One or both STEP files not found")

    from ..backends.library_utils_manager import ensure_cadquery

    if not ensure_cadquery():
        return error("cadquery is required for STEP diff but could not be installed. Install manually: pip install cadquery")

    args = [old_step, new_step]
    if output_step:
        args.extend(["-o", output_step])

    script = get_tools_path() / "step_diff.py"
    try:
        result = run_script(script, args, timeout=300)
    except RuntimeError as exc:
        return error(f"Failed to diff STEP models: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "output_step": output_step,
    })


def _audit_3d_models(new_dir: str, ref_dir: str) -> dict[str, Any]:
    """Audit generated 3D models against reference STEP files."""
    if not new_dir or not ref_dir:
        return error("Both new_dir and ref_dir are required")
    if not Path(new_dir).exists() or not Path(ref_dir).exists():
        return error("One or both directories not found")

    from ..backends.library_utils_manager import ensure_cadquery, get_generator_src_path

    if not ensure_cadquery():
        return error("cadquery is required for 3D model auditing but could not be installed.")

    script = get_generator_src_path() / "generators" / "tools" / "model" / "auditor.py"
    args = ["--new_step_dir", new_dir, "--ref_step_dir", ref_dir]

    try:
        result = run_script(script, args, timeout=600)
    except RuntimeError as exc:
        return error(f"Failed to audit 3D models: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


def _validate_3d_model(new_step: str, ref_step: str) -> dict[str, Any]:
    """Validate 3D model geometry with volume equality check."""
    if not new_step:
        return error("new_step is required")
    if not Path(new_step).exists():
        return error(f"File not found: {new_step}")

    from ..backends.library_utils_manager import ensure_cadquery, get_generator_src_path

    if not ensure_cadquery():
        return error("cadquery is required for 3D model validation but could not be installed.")

    script = get_generator_src_path() / "generators" / "tools" / "model" / "validator.py"
    args = ["--new", new_step]
    if ref_step and Path(ref_step).exists():
        args.extend(["--ref", ref_step])

    try:
        result = run_script(script, args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to validate 3D model: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-3000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
        "valid": result["returncode"] == 0,
    })


def _reduce_step_size(input_step: str, output_step: str) -> dict[str, Any]:
    """Reduce STEP file size by removing redundant data."""
    if not input_step or not output_step:
        return error("Both input_step and output_step are required")
    if not Path(input_step).exists():
        return error(f"Input file not found: {input_step}")

    from ..backends.library_utils_manager import get_generator_src_path

    script = get_generator_src_path() / "generators" / "tools" / "model" / "stepreduce.py"
    args = [input_step, output_step]

    try:
        result = run_script(script, args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to reduce STEP size: {exc}")

    original_size = os.path.getsize(input_step)
    new_size = os.path.getsize(output_step) if Path(output_step).exists() else 0

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-2000:] if result["stdout"] else "",
        "errors": result["stderr"][-1000:] if result["stderr"] else "",
        "original_size_bytes": original_size,
        "new_size_bytes": new_size,
        "reduction_percent": round((1 - new_size / original_size) * 100, 1) if original_size > 0 else 0,
    })


def _add_step_license(step_dir: str, license_text: str) -> dict[str, Any]:
    """Add license metadata to STEP files."""
    if not step_dir:
        return error("step_dir is required")
    if not Path(step_dir).exists():
        return error(f"Directory not found: {step_dir}")

    from ..backends.library_utils_manager import get_generator_src_path

    script = get_generator_src_path() / "generators" / "tools" / "model" / "add_license.py"
    args = [step_dir]
    if license_text:
        args.extend(["--license", license_text])

    try:
        result = run_script(script, args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to add license: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-2000:] if result["stdout"] else "",
        "errors": result["stderr"][-1000:] if result["stderr"] else "",
        "step_dir": step_dir,
    })


# ---------------------------------------------------------------------------
# Consistency checking
# ---------------------------------------------------------------------------


def _check_connector_consistency(sym_lib_path: str, fp_lib_path: str) -> dict[str, Any]:
    """Cross-validate symbol pins vs footprint pads for connectors."""
    if not sym_lib_path or not fp_lib_path:
        return error("Both sym_lib_path and fp_lib_path are required")
    if not Path(sym_lib_path).exists() or not Path(fp_lib_path).exists():
        return error("One or both paths not found")

    script = get_tools_path() / "check_neutrik_connectors.py"
    args = [sym_lib_path, fp_lib_path]

    try:
        result = run_script(script, args, timeout=120)
    except RuntimeError as exc:
        return error(f"Failed to check connector consistency: {exc}")

    return ok({
        "returncode": result["returncode"],
        "output": result["stdout"][-5000:] if result["stdout"] else "",
        "errors": result["stderr"][-2000:] if result["stderr"] else "",
    })


# ---------------------------------------------------------------------------
# Existing operations (preserved)
# ---------------------------------------------------------------------------


def _global_kicad_share() -> Path | None:
    """Return the global KiCad stock-data (``share/kicad``) directory.

    Per the official docs (*kicad.adoc §Advanced environment variables*),
    ``KICAD_STOCK_DATA_HOME`` overrides the base path for stock data
    including default libraries.  If unset, we derive it from the CLI
    binary path (…/bin/kicad-cli.exe → …/share/kicad).
    """
    import os

    stock = os.environ.get("KICAD_STOCK_DATA_HOME")
    if stock:
        p = Path(stock)
        if p.is_dir():
            return p

    from ..connection.cli_manager import find_kicad_cli

    cli = find_kicad_cli()
    if cli:
        share = Path(cli).parent.parent / "share" / "kicad"
        if share.is_dir():
            return share
    return None


def _search_libraries(query: str, lib_type: str) -> dict[str, Any]:
    """Search library directories for matching symbols/footprints.

    Searches both the user's local library directory and the global KiCad
    installation libraries so that standard parts (Device, Connector, etc.)
    are found even when the user has no local clones.
    """
    subdir = "symbols" if lib_type == "symbol" else "footprints"
    search_dirs: list[Path] = [config.KICAD_DOCUMENTS_HOME / subdir]

    # Also search the global KiCad installation share directory.
    share = _global_kicad_share()
    if share:
        search_dirs.append(share / subdir)

    results: list[dict] = []
    q = query.lower()
    seen: set[str] = set()

    for search_dir in search_dirs:
        if not search_dir.exists():
            continue
        for ext in ("*.kicad_sym", "*.pretty") if lib_type == "symbol" else ("*.pretty",):
            for path in search_dir.rglob(ext):
                if q in path.stem.lower() and str(path) not in seen:
                    seen.add(str(path))
                    results.append({"name": path.stem, "path": str(path), "type": lib_type})

    return ok({"results": results[:50], "count": len(results)})


def _list_library_tables(lib_type: str) -> dict[str, Any]:
    """Read the symbol/footprint library table."""
    table_name = "sym-lib-table" if lib_type == "symbol" else "fp-lib-table"
    table_path = config.KICAD_CONFIG_HOME / table_name

    if not table_path.exists():
        return ok({"libraries": [], "note": f"No {table_name} found at {table_path}"})

    content = table_path.read_text(encoding="utf-8")
    libs: list[dict] = []
    for line in content.split("(lib"):
        if "name" in line:
            name = ""
            uri = ""
            if "(name " in line:
                name = line.split("(name ")[1].split(")")[0].strip('"')
            if "(uri " in line:
                uri = line.split("(uri ")[1].split(")")[0].strip('"')
            if name:
                libs.append({"name": name, "uri": uri})

    return ok({"libraries": libs, "count": len(libs)})
