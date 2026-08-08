"""
MCP Resources and Prompts — browsable context and templated workflows.

Resources provide read-only context the LLM can browse without a tool call.
Prompts provide pre-built instruction templates for common workflows.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from .framework import prompt, resource
from .lookups import LAYER_NAME_TO_ID

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


@resource("kicad://capabilities", "Capabilities", "Available KiCad control layers and system info")
async def _resource_capabilities() -> str:
    """Report system capabilities."""
    from .connection.cli_manager import is_kicad_cli_available

    def _ipc_ok() -> bool:
        try:
            import kipy  # noqa: F401
        except ImportError:
            return False
        try:
            from .backends.ipc_backend import is_ipc_available

            return is_ipc_available()
        except Exception:  # noqa: BLE001
            return False

    def _swig_ok() -> bool:
        try:
            import pcbnew  # noqa: F401

            return True
        except ImportError:
            return False

    caps = {
        "kicad_cli": is_kicad_cli_available(),
        "ipc_api": _ipc_ok(),
        "swig_pcbnew": _swig_ok(),
        "layers_count": len(LAYER_NAME_TO_ID),
        "routers": [
            "kicad_system", "kicad_project", "kicad_board", "kicad_board_export",
            "kicad_board_check", "kicad_schematic", "kicad_footprint", "kicad_symbol",
            "kicad_gerber", "kicad_jobset", "kicad_library", "kicad_swig",
            "kicad_analysis", "kicad_codegen", "kicad_calculator", "kicad_workflow",
            "kicad_worksheet",
        ],
    }
    return json.dumps(caps, indent=2)


@resource("kicad://layers", "Board Layers", "Complete list of KiCad board layer names and IDs")
async def _resource_layers() -> str:
    """List all board layers."""
    layers = [{"id": id_, "name": name} for name, id_ in sorted(LAYER_NAME_TO_ID.items(), key=lambda x: x[1])]
    return json.dumps({"layers": layers, "count": len(layers)}, indent=2)


@resource("kicad://export-formats", "Export Formats", "All available export formats for PCB and schematic")
async def _resource_exports() -> str:
    """List all export formats."""
    return json.dumps({
        "pcb_exports": [
            "gerbers", "pdf", "svg", "png", "dxf", "ps", "drill", "position",
            "step", "stl", "stpz", "glb", "3dpdf", "brep", "ply", "u3d", "xao",
            "vrml", "stats", "ipc2581", "ipcd356", "odb", "gencad", "render",
        ],
        "sch_exports": ["pdf", "svg", "png", "dxf", "ps", "bom", "netlist", "python_bom"],
        "netlist_formats": ["kicadsexpr", "kicadxml", "cadstar", "orcadpcb2", "spice", "spicemodel", "pads", "allegro"],
    }, indent=2)


@resource("kicad://calculators", "Calculators", "Available PCB calculators (no KiCad needed)")
async def _resource_calculators() -> str:
    """List available calculators."""
    return json.dumps({
        "calculators": [
            {"name": "track_width", "desc": "IPC-2221 track width from current/temp rise"},
            {"name": "track_current", "desc": "IPC-2221 max current capacity from track width/temp rise"},
            {"name": "via_size", "desc": "Via electrical/thermal properties"},
            {"name": "rf_attenuator", "desc": "RF attenuator resistor values (PI/Tee/Bridged Tee/Splitter)"},
            {"name": "transmission_line", "desc": "Transmission line impedance (microstrip/stripline/coaxial)"},
            {"name": "regulator", "desc": "Voltage regulator resistor values"},
            {"name": "electrical_spacing", "desc": "Minimum clearance by voltage (IPC-2221)"},
            {"name": "color_code", "desc": "Resistor color code to value"},
            {"name": "e_series", "desc": "Closest E-series standard value"},
            {"name": "board_class", "desc": "IPC board class info"},
            {"name": "ipc_pad", "desc": "IPC-7351 compliant pad dimensions for footprints"},
        ],
    }, indent=2)


@resource("kicad://klc-rules", "KLC Rules", "KiCad Library Convention rules for symbols, footprints, and 3D models")
async def _resource_klc_rules() -> str:
    """List all KLC rule categories and their descriptions."""
    return json.dumps({
        "description": "The KiCad Library Convention (KLC) defines standards for library quality.",
        "categories": {
            "symbol": {
                "prefix": "S",
                "rules": {
                    "S1": "General requirements (file format, version)",
                    "S2": "Library organization",
                    "S3": "Graphics (origin centering, text size, outline, fill, pin offset)",
                    "S4": "Pins (general, grouping, stacking, electrical type, unconnected, hidden)",
                    "S5": "Properties (footprint link, footprint filters)",
                    "S6": "Units (reference designators, fields/metadata)",
                    "S7": "Special (power flags, graphical symbols)",
                },
            },
            "footprint": {
                "prefix": "F",
                "rules": {
                    "F1": "General requirements",
                    "F2": "Naming conventions",
                    "F3": "Pad and hole dimensions",
                    "F4": "Courtyard requirements",
                    "F5": "Silkscreen and fabrication layers",
                    "F6": "Pad requirements (SMD/THT)",
                    "F7": "Through-hole specifics (placement, anchor, pad 1, annular ring, drill)",
                    "F8": "3D model requirements",
                    "F9": "Footprint metadata and properties",
                },
            },
            "general": {
                "prefix": "G",
                "rules": {
                    "G1": "General (naming, line endings, fonts, embedded files)",
                    "G2": "Version control",
                    "G3": "Translation and localization",
                },
            },
            "model": {
                "prefix": "M",
                "rules": {
                    "M1": "3D model requirements (format, orientation, scale)",
                    "M2": "3D model quality (color, materials, origin)",
                },
            },
        },
        "automated_checks": "38 of 84 spec rules have automated check scripts (check_symbol.py, check_footprint.py)",
        "usage": "Use kicad_library → check_klc_symbol / check_klc_footprint to validate against these rules.",
    }, indent=2)


@resource("kicad://spice-models", "SPICE Models", "Built-in SPICE simulation models available in KiCad")
async def _resource_spice_models() -> str:
    """List built-in SPICE models."""
    return json.dumps({
        "description": "KiCad includes built-in SPICE models for common components.",
        "models": [
            {
                "name": "kicad_builtin_vdiff",
                "type": "voltage differential sensor",
                "pins": ["in+", "in-", "out"],
                "description": "Measures voltage difference between two nodes",
            },
            {
                "name": "kicad_builtin_varistor",
                "type": "varistor / TVS",
                "pins": ["A", "B"],
                "params": {"threshold": "1k", "rdyn": "1", "rleak": "100MEG"},
                "description": "Voltage-dependent resistor with threshold",
            },
            {
                "name": "kicad_builtin_opamp",
                "type": "operational amplifier (single)",
                "pins": ["in+", "in-", "vcc", "vee", "out"],
                "params": {"POLE": "20", "GAIN": "20k", "VOFF": "10m", "ROUT": "10"},
                "description": "Single-pole opamp with output limiting",
            },
            {
                "name": "kicad_builtin_opamp_dual",
                "type": "operational amplifier (dual)",
                "pins": ["out1", "in1-", "in1+", "vee", "in2+", "in2-", "out2", "vcc"],
                "params": {"POLE": "20", "GAIN": "20k", "VOFF": "10m", "ROUT": "10"},
                "description": "Dual opamp using two single opamp models",
            },
            {
                "name": "kicad_builtin_opamp_quad",
                "type": "operational amplifier (quad)",
                "pins": ["out1", "in1-", "in1+", "vcc", "in2+", "in2-", "out2", "out3", "in3-", "in3+", "vee", "in4+", "in4-", "out4"],
                "params": {"POLE": "20", "GAIN": "20k", "VOFF": "10m", "ROUT": "10"},
                "description": "Quad opamp using four single opamp models",
            },
            {
                "name": "pot_dual",
                "type": "dual potentiometer",
                "pins": ["r1A", "wA", "r0A", "r1B", "wB", "r0B"],
                "params": {"Rtot": "1k", "wpos": "0.4"},
                "description": "Dual-gang potentiometer model",
            },
        ],
        "usage": "Use these models in SPICE simulations via kicad_analysis → simulate.",
    }, indent=2)


@resource("kicad://library-utils", "Library Utils", "Available KLC check and library management operations")
async def _resource_library_utils() -> str:
    """List available library utility operations."""
    return json.dumps({
        "description": "Library utility operations powered by kicad-library-utils and kicad-footprint-generator repos.",
        "repos": {
            "kicad-library-utils": "KLC compliance checks, file format editing, symbol generators, visual diff",
            "kicad-footprint-generator": "Parametric footprint generation with IPC-7351 compliance",
        },
        "clone_on_demand": "Repos are auto-cloned to ~/.cache/kicad-eda-mcp/ on first use.",
        "operations": {
            "kicad_library": [
                "check_klc_symbol", "check_klc_footprint", "check_3d_coverage",
                "compare_libraries", "check_lib_table",
                "parse_footprint", "create_footprint", "edit_footprint",
                "parse_symbol_library", "create_symbol", "edit_symbol",
                "generate_symbol_from_csv",
                "convert_pads_to_roundrect", "rename_footprints", "count_footprints",
                "check_3d_models", "pack_symbol_library", "lib_status",
            ],
            "kicad_footprint": [
                "list_generators", "generate_footprint", "generate_batch",
                "dry_run_generation", "calc_ipc_pad", "generate_gallery",
            ],
        },
    }, indent=2)


@resource("kicad://quality-gates", "Quality Gates", "Available quality gate operations and their descriptions")
async def _resource_quality_gates() -> str:
    """List available quality gate operations."""
    return json.dumps({
        "description": "Cascading quality gates for design verification. Run project_quality_gate for a go/no-go answer.",
        "router": "kicad_quality_gates",
        "gates": {
            "project_quality_gate": "Top-level cascading gate — runs all sub-gates, returns PASS/FAIL/BLOCKED",
            "schematic_quality_gate": "Schematic completeness (ERC, annotation, missing footprints)",
            "schematic_connectivity_gate": "Net connectivity (unconnected pins, single-pin nets)",
            "pcb_quality_gate": "PCB design rules via DRC",
            "pcb_placement_quality_gate": "Placement geometry (overlaps, off-board, unconnected nets)",
            "pcb_transfer_quality_gate": "Schematic↔PCB net parity",
            "manufacturing_quality_gate": "Manufacturing readiness (drill, annular ring, board outline)",
        },
        "other_operations": {
            "design_review_snapshot": "One-call board+schematic review (bundles 8+ queries)",
            "drc_progress": "DRC violation count over time (tracks progress in fix loops)",
            "project_checkpoint": "Snapshot project files for rollback safety",
            "project_restore_checkpoint": "Restore project from a checkpoint",
            "project_list_checkpoints": "List available checkpoints",
            "bus_syntax_help": "KiCad bus syntax reference",
        },
        "usage": "Use kicad_quality_gates → project_quality_gate with pcb_file and sch_file for a complete go/no-go check.",
    }, indent=2)


@resource("kicad://subcircuit-templates", "Subcircuit Templates", "Available pre-built circuit templates for rapid design")
async def _resource_subcircuit_templates() -> str:
    """List available subcircuit templates with full data."""
    try:
        from .template_data import SUBCIRCUIT_TEMPLATES
        return json.dumps({
            "description": "Pre-built circuit definitions for common subcircuits. Each template includes verified component values and net connections. Instantiate using kicad_schematic_edit operations.",
            "templates": SUBCIRCUIT_TEMPLATES,
            "count": len(SUBCIRCUIT_TEMPLATES),
            "usage": "Read the template data, then use kicad_schematic_edit → add_component and add_wire to instantiate the circuit with the user's specific values.",
        }, indent=2)
    except Exception as e:
        return json.dumps({"error": str(e)})


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


@prompt("review_design", "Review a PCB design for common issues")
async def _prompt_review() -> str:
    return """Review the KiCad PCB design for common issues:

1. Run DRC: Use `kicad_board_check` → `drc` to check for design rule violations
2. Check board statistics: Use `kicad_board_export` → `stats` for overview
3. Verify stackup: Use `kicad_board` → `get_stackup`
4. Check net classes: Use `kicad_project` → `get_net_classes`
5. Analyze signal integrity: Use `kicad_analysis` → `signal_integrity`
6. Analyze power integrity: Use `kicad_analysis` → `power_integrity`
7. Check KLC compliance of footprints: Use `kicad_library` → `check_klc_footprint` on any custom footprints
8. Check 3D model coverage: Use `kicad_library` → `check_3d_coverage` to verify all footprints have 3D models

Report any violations, warnings, or potential improvements."""


@prompt("check_manufacturability", "Check if a design is ready for manufacturing")
async def _prompt_manufacturability() -> str:
    return """Check if the KiCad design is ready for manufacturing:

1. Run full design check: Use `kicad_workflow` → `full_design_check`
2. Export manufacturing package: Use `kicad_workflow` → `export_manufacturing_package`
3. Verify all outputs were generated successfully
4. Check for common manufacturing issues:
   - Unconnected nets
   - Design rule violations
   - Missing footprints
   - Silkscreen on pads
5. Verify footprint KLC compliance: Use `kicad_library` → `check_klc_footprint` on custom footprints
6. Check 3D model coverage: Use `kicad_library` → `check_3d_coverage`

Provide a go/no-go recommendation with specific issues to fix."""


@prompt("explain_netlist", "Explain the netlist and connectivity of a design")
async def _prompt_netlist() -> str:
    return """Analyze the netlist and connectivity of the KiCad design:

1. Export netlist: Use `kicad_schematic` → `export_netlist`
2. Get board nets: Use `kicad_board` → `get_nets`
3. Check connectivity: Use `kicad_board` → `get_connected_items`
4. Identify critical nets (power, high-speed, differential pairs)
5. Report net count, critical connections, and any connectivity issues

Provide a clear summary of the circuit's connectivity."""


@prompt("check_klc_compliance", "Check library compliance against KiCad Library Convention")
async def _prompt_klc() -> str:
    return """Check KiCad library files for KLC (KiCad Library Convention) compliance:

1. For symbols: Use `kicad_library` → `check_klc_symbol` with the library path and verbosity level 2
2. For footprints: Use `kicad_library` → `check_klc_footprint` with footprint paths and verbosity level 2
3. Review violations: Each violation includes the rule ID (e.g., F5.1, S4.2) and description
4. Look up rule details: Read the `kicad://klc-rules` resource to understand what each rule requires
5. Fix violations: Use `kicad_library` → `edit_footprint` or `edit_symbol` to correct issues
6. Re-check: Run the KLC check again to verify fixes

Common issues to look for:
- Silk line widths not meeting KLC standards (F5.1)
- Courtyard clearance insufficient (F6.3)
- Pin naming/numbering inconsistencies (S4.x)
- Missing metadata (description, keywords, datasheet)

Provide a summary of all violations grouped by severity (error/warning)."""


@prompt("create_custom_footprint", "Create a custom footprint with IPC-7351 compliant pads")
async def _prompt_create_fp() -> str:
    return """Create a custom KiCad footprint with manufacturing-compliant pad dimensions:

1. Calculate pad sizes: Use `kicad_footprint` → `calc_ipc_pad` with the package dimensions
   - package_type: "gullwing" (SOIC/QFP) or "nolead" (QFN/DFN)
   - density_level: "least", "nominal", or "most"
2. Generate footprint: Use `kicad_footprint` → `generate_footprint` with the appropriate generator
   - List available generators first: `kicad_footprint` → `list_generators`
3. Verify KLC compliance: Use `kicad_library` → `check_klc_footprint` on the generated file
4. Preview: Use `kicad_footprint` → `export_svg` to render the footprint
5. If no generator exists, create manually: Use `kicad_library` → `create_footprint`

For standard packages, prefer the parametric generator over manual creation."""


@prompt("create_custom_symbol", "Create a custom symbol from a pinout CSV")
async def _prompt_create_sym() -> str:
    return """Create a custom KiCad symbol from a pinout table:

1. Prepare CSV: Create a CSV with columns: pin_number, pin_name, pin_type, unit
   - pin_type: input, output, bidirectional, power_in, power_out, passive, etc.
2. Generate: Use `kicad_library` → `generate_symbol_from_csv` with the CSV path
3. Verify KLC compliance: Use `kicad_library` → `check_klc_symbol` on the generated library
4. Preview: Use `kicad_symbol` → `export_svg` to render the symbol
5. For MCUs: Consider using specialized generators instead:
   - STM32: `kicad_symbol` → `generate_stm32` (from STM32CubeMX XML)
   - AVR: `kicad_symbol` → `generate_avr` (from IO mux CSV)

The CSV generator auto-arranges pins by unit and computes body dimensions."""


@prompt("design_review_loop", "Iterative design review: review → identify issues → fix → re-check until PASS")
async def _prompt_design_review_loop() -> str:
    return """Perform an iterative design review loop on the KiCad project:

## Step 1: Snapshot
Use `kicad_quality_gates` → `design_review_snapshot` with the PCB file (and schematic if available).
Review the overall health and violation list.

## Step 2: Run Quality Gates
Use `kicad_quality_gates` → `project_quality_gate` with both pcb_file and sch_file.
Note the status (PASS/FAIL/BLOCKED) and any blocking issues.

## Step 3: Fix Blocking Issues
For each blocking issue:
- DRC errors: Use `kicad_board` operations to fix (move footprints, adjust tracks, etc.)
- ERC errors: Use `kicad_schematic_edit` operations to fix (add wires, labels, fix connections)
- Unannotated components: Annotate them
- Missing board outline: Add Edge.Cuts outline

## Step 4: Create Checkpoint
Before making changes, use `kicad_quality_gates` → `project_checkpoint` to snapshot the project.
This allows rollback if fixes make things worse.

## Step 5: Re-run Quality Gates
After fixes, run `project_quality_gate` again. Check `drc_progress` to see if violation count decreased.

## Step 6: Repeat
Continue the loop until project_quality_gate returns PASS.

## Step 7: Final Verification
Once PASS, export the manufacturing package using `kicad_workflow` → `export_manufacturing_package`.

Report the final status, number of iterations, and any remaining warnings."""


@prompt("fix_blocking_issues", "Systematically resolve all blocking issues from a quality gate run")
async def _prompt_fix_blocking() -> str:
    return """Systematically fix all blocking issues identified by quality gates:

1. **Get current issues**: Run `kicad_quality_gates` → `project_quality_gate` to get the full list of blocking issues.

2. **Create checkpoint**: Use `kicad_quality_gates` → `project_checkpoint` before making any changes.

3. **Categorize issues** by type:
   - **DRC errors** (clearance, width, courtyard): Fix with `kicad_board` → `move_footprint`, `add_track`, etc.
   - **ERC errors** (pin conflicts, unconnected): Fix with `kicad_schematic_edit` → `add_wire`, `add_label`, etc.
   - **Annotation issues** (R?, U?): Annotate components
   - **Parity issues** (schematic↔PCB mismatch): Re-sync from schematic
   - **Manufacturing issues** (drill, annular ring): Adjust design rules or geometry

4. **Fix by priority**: Address errors before warnings. Fix the highest-impact issues first.

5. **After each fix batch**: Re-run the specific gate (e.g., `pcb_quality_gate`) to verify the fix worked.

6. **Track progress**: Use `kicad_quality_gates` → `drc_progress` to see if violation count is trending down.

7. **If stuck**: Restore from checkpoint using `project_restore_checkpoint` and try a different approach.

8. **Final check**: Run `project_quality_gate` one more time to confirm all blocking issues are resolved.

Report what was fixed, what remains, and the before/after violation counts."""


@prompt("manufacturing_release_checklist", "Complete pre-manufacturing verification checklist")
async def _prompt_mfg_checklist() -> str:
    return """Complete the manufacturing release checklist for the KiCad project:

## Phase 1: Design Verification
- [ ] Run `kicad_quality_gates` → `project_quality_gate` — must be PASS
- [ ] Run `kicad_quality_gates` → `manufacturing_quality_gate` — must be PASS
- [ ] Check `drc_progress` — verify violations are at zero or acceptable

## Phase 2: Footprint Verification
- [ ] Run `kicad_library` → `check_klc_footprint` on any custom footprints
- [ ] Run `kicad_library` → `check_3d_coverage` — verify all footprints have 3D models
- [ ] Verify all footprints have correct pad sizes and drill holes

## Phase 3: Export Verification
- [ ] Export Gerbers: `kicad_board_export` → `gerbers`
- [ ] Export Drill: `kicad_board_export` → `drill`
- [ ] Export Position: `kicad_board_export` → `position`
- [ ] Export BOM: `kicad_schematic` → `export_bom`
- [ ] Export 3D STEP (optional): `kicad_board_export` → `step`
- [ ] Verify all output files were created successfully

## Phase 4: Final Package
- [ ] Use `kicad_workflow` → `export_manufacturing_package` to create the complete fab bundle
- [ ] Verify the zip/archive contains all required files
- [ ] Check Gerber job file (.gbrjob) for correct layer mapping

## Phase 5: Sign-off
Report:
- Quality gate status (PASS/FAIL)
- Number of DRC/ERC violations (should be 0)
- List of exported files
- Any warnings or recommendations
- Go/no-go recommendation for manufacturing

If any checklist item fails, do NOT proceed with manufacturing export until resolved."""
