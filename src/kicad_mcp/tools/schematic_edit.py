"""
kicad_schematic_edit router — schematic creation and editing via kicad-sch-api.

This router provides full schematic editing capabilities using the pure-Python
kicad-sch-api library. No running KiCad instance is needed for these operations.

Operations: create, load, save, add_component, remove_component, move_component,
add_wire, add_wire_between_pins, add_label, add_junction, add_sheet,
list_components, list_nets, get_info, connectivity_check.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..framework import error, ok, router

logger = logging.getLogger(__name__)

# Module-level schematic state (one schematic at a time)
_current_schematic: Any = None
_current_path: str | None = None

OPERATIONS = {
    # File lifecycle
    "create": "Create a new schematic. Params: name.",
    "load": "Load an existing .kicad_sch file. Params: schematic_path.",
    "save": "Save the current schematic. Params: output_path (optional, saves in-place if omitted).",
    "get_info": "Get summary of current schematic: components, wires, junctions, labels, sheets.",
    # Components
    "add_component": "Add a component to the schematic. Params: lib_id, reference, value, x_mm, y_mm, footprint.",
    "remove_component": "Remove a component by reference. Params: reference.",
    "move_component": "Move a component to a new position. Params: reference, x_mm, y_mm.",
    "rotate_component": "Rotate a component by angle degrees. Params: reference, rotation_deg.",
    "list_components": "List all components in the schematic.",
    "filter_components": "Filter components by lib_id, value, or reference. Params: lib_id, value, reference.",
    # Component properties
    "set_component_property": "Set/update a component property (Value, Footprint, MPN, etc.). Params: reference, property_name, property_value.",
    "get_component_property": "Get a component property value. Params: reference, property_name.",
    "add_component_property": "Add a new custom property to a component. Params: reference, property_name, property_value, hidden.",
    "remove_component_property": "Remove a property from a component. Params: reference, property_name.",
    # Component placement helpers
    "add_ic": "Add an IC with pin positioned at a point. Params: lib_id, reference, value, pin_number, x_mm, y_mm.",
    "add_with_pin_at": "Place component by aligning a specific pin to a position. Params: lib_id, reference, pin_number, x_mm, y_mm.",
    "get_pins_info": "Get all pins of a component with positions. Params: reference.",
    # Wires
    "add_wire": "Add a wire between two absolute positions. Params: start_x_mm, start_y_mm, end_x_mm, end_y_mm.",
    "add_wire_between_pins": "Add a wire connecting two component pins. Params: comp1_ref, pin1, comp2_ref, pin2.",
    "add_wire_to_pin": "Add a wire from a position to a component pin. Params: x_mm, y_mm, reference, pin_number.",
    "remove_wire": "Remove a wire by UUID. Params: uuid.",
    # Labels
    "add_label": "Add a net label. Params: text, x_mm, y_mm, rotation_deg, size_mm.",
    "add_label_to_pin": "Add a net label attached to a pin. Params: reference, pin_number, text.",
    "add_hierarchical_label": "Add a hierarchical label for sheet connections. Params: text, x_mm, y_mm, rotation_deg.",
    "add_global_label": "Add a global label for cross-sheet nets. Params: text, x_mm, y_mm, rotation_deg.",
    "remove_label": "Remove a label by UUID. Params: uuid.",
    # Junctions
    "add_junction": "Add a wire junction. Params: x_mm, y_mm.",
    # No-connects
    "add_no_connect": "Add a no-connect flag at a position. Params: x_mm, y_mm.",
    # Bus entries
    "add_bus_entry": "Add a bus entry element. Params: x_mm, y_mm, dx_mm, dy_mm.",
    # Text annotations
    "add_text": "Add text annotation to schematic. Params: text, x_mm, y_mm, rotation_deg, size_mm.",
    "add_text_box": "Add a text box annotation. Params: text, x_mm, y_mm, width_mm, height_mm.",
    "remove_text": "Remove a text annotation by UUID. Params: uuid.",
    # Sheets
    "add_sheet": "Add a hierarchical sheet. Params: name, filename, x_mm, y_mm, width_mm, height_mm.",
    "add_sheet_pin": "Add a pin to a hierarchical sheet. Params: uuid (sheet UUID), text (pin name), x_mm, y_mm.",
    "remove_sheet": "Remove a hierarchical sheet by UUID. Params: uuid.",
    # Metadata
    "set_title_block": "Set title block metadata. Params: title, date_str, rev, company.",
    "set_paper_size": "Set paper size (A4, A3, A2, A1, A0, USLetter, etc.). Params: paper.",
    # Connectivity
    "connectivity_check": "Check if two pins are connected. Params: comp1_ref, pin1, comp2_ref, pin2.",
    "get_net_for_pin": "Get the net name for a pin. Params: reference, pin_number.",
    "get_connected_pins": "Get all pins connected to a given pin. Params: reference, pin_number.",
    # Validation
    "get_validation": "Get validation summary for the schematic. No params.",
    # Additional operations
    "auto_route_pins": "Auto-route wires between two component pins. Params: comp1_ref, pin1, comp2_ref, pin2.",
    "connect_pins_with_wire": "Connect two component pins with a wire. Params: comp1_ref, pin1, comp2_ref, pin2.",
    "get_statistics": "Get comprehensive schematic statistics. No params.",
    "export_to_python": "Export the schematic as reproducible Python code. No params.",
    "backup": "Create a backup of the current schematic. No params.",
    "translate_component": "Translate a component by an offset. Params: reference, dx_mm, dy_mm.",
    "align_pin": "Align a specific pin of a component to a target position. Params: reference, pin_number, x_mm, y_mm.",
    "update_from_library": "Update component from symbol library. Params: reference.",
    "add_rectangle": "Add a rectangle graphic to the schematic. Params: x_mm, y_mm, width_mm, height_mm.",
    "remove_rectangle": "Remove a rectangle by UUID. Params: uuid.",
}


def _require_schematic() -> Any:
    """Return the current schematic or raise."""
    global _current_schematic
    if _current_schematic is None:
        raise RuntimeError("No schematic loaded. Call 'create' or 'load' first.")
    return _current_schematic


@router("kicad_schematic_edit", "Schematic creation and editing via kicad-sch-api (pure Python, no KiCad needed).", OPERATIONS)
async def kicad_schematic_edit(
    operation: str,
    # File lifecycle
    name: str = "untitled",
    schematic_path: str = "",
    output_path: str = "",
    # Components
    lib_id: str = "",
    reference: str = "",
    value: str = "",
    x_mm: float | None = None,
    y_mm: float | None = None,
    footprint: str = "",
    # Wires
    start_x_mm: float | None = None,
    start_y_mm: float | None = None,
    end_x_mm: float | None = None,
    end_y_mm: float | None = None,
    comp1_ref: str = "",
    pin1: str = "",
    comp2_ref: str = "",
    pin2: str = "",
    pin_number: str = "",
    # Labels
    text: str = "",
    rotation_deg: float = 0.0,
    size_mm: float = 1.27,
    # Sheets
    width_mm: float = 200.0,
    height_mm: float = 200.0,
    filename: str = "",
    # Properties
    property_name: str = "",
    property_value: str = "",
    hidden: bool = False,
    # UUIDs (for remove operations)
    uuid: str = "",
    # Bus entry size
    dx_mm: float = 7.62,
    dy_mm: float = 5.08,
    # Metadata
    paper: str = "A4",
    title: str = "",
    date_str: str = "",
    rev: str = "",
    company: str = "",
) -> dict[str, Any]:
    """Schematic editing router using kicad-sch-api."""
    global _current_schematic, _current_path

    # --- File lifecycle ---
    if operation == "create":
        try:
            from ..deps import ensure_kicad_sch_api
            if not ensure_kicad_sch_api():
                return error(
                    "kicad-sch-api is required for schematic editing but could not be installed. "
                    "Install manually: pip install kicad-sch-api"
                )
            import kicad_sch_api as ksa
            _current_schematic = ksa.create_schematic(name or "untitled")
            _current_path = None
            comp_count = len(list(_current_schematic.components))
            return ok({
                "name": name or "untitled",
                "component_count": comp_count,
                "message": f"Schematic '{name or 'untitled'}' created",
            })
        except Exception as e:
            return error(f"Failed to create schematic: {e}", error_detail=str(e))

    elif operation == "load":
        if not schematic_path:
            return error("load requires schematic_path")
        try:
            from ..deps import ensure_kicad_sch_api
            if not ensure_kicad_sch_api():
                return error(
                    "kicad-sch-api is required for schematic editing but could not be installed. "
                    "Install manually: pip install kicad-sch-api"
                )
            import kicad_sch_api as ksa
            _current_schematic = ksa.load_schematic(schematic_path)
            _current_path = schematic_path
            comp_count = len(list(_current_schematic.components))
            return ok({
                "file_path": schematic_path,
                "component_count": comp_count,
                "message": f"Schematic loaded from {schematic_path}",
            })
        except FileNotFoundError:
            return error(f"File not found: {schematic_path}")
        except Exception as e:
            return error(f"Failed to load schematic: {e}", error_detail=str(e))

    elif operation == "save":
        try:
            sch = _require_schematic()
            save_path = output_path or _current_path
            if not save_path:
                return error("No output_path specified and no file was previously loaded. "
                             "Provide output_path to save to a new file.")
            sch.save(save_path)
            _current_path = save_path
            return ok({"file_path": save_path}, message=f"Schematic saved to {save_path}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to save schematic: {e}", error_detail=str(e))

    elif operation == "get_info":
        try:
            sch = _require_schematic()
            components = list(sch.components)
            wires = list(sch.wires) if hasattr(sch, "wires") else []
            labels = list(sch.labels) if hasattr(sch, "labels") else []
            junctions = list(sch.junctions) if hasattr(sch, "junctions") else []
            # sheets is a SheetManager, not directly iterable
            sheet_count = 0
            try:
                if hasattr(sch, "sheets"):
                    sheet_count = len(list(sch.sheets))
            except Exception:
                sheet_count = 0
            return ok({
                "component_count": len(components),
                "wire_count": len(wires),
                "label_count": len(labels),
                "junction_count": len(junctions),
                "sheet_count": sheet_count,
                "file_path": _current_path,
            })
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get info: {e}", error_detail=str(e))

    # --- Components ---
    elif operation == "add_component":
        if not lib_id or not reference:
            return error("add_component requires lib_id and reference")
        try:
            sch = _require_schematic()
            comp = sch.components.add(
                lib_id=lib_id,
                reference=reference,
                value=value or reference,
                position=(x_mm or 100.0, y_mm or 100.0),
                footprint=footprint or None,
            )
            return ok({
                "reference": comp.reference,
                "lib_id": comp.lib_id,
                "value": comp.value,
                "position": {"x_mm": comp.position.x, "y_mm": comp.position.y},
            }, message=f"Component {reference} added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add component: {e}", error_detail=str(e))

    elif operation == "remove_component":
        if not reference:
            return error("remove_component requires reference")
        try:
            sch = _require_schematic()
            sch.components.remove(reference)
            return ok({"reference": reference}, message=f"Component {reference} removed")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove component: {e}", error_detail=str(e))

    elif operation == "move_component":
        if not reference or x_mm is None or y_mm is None:
            return error("move_component requires reference, x_mm, y_mm")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            old_pos = (comp.position.x, comp.position.y)
            comp.move_to(x_mm, y_mm)
            return ok({
                "reference": reference,
                "old_position": {"x_mm": old_pos[0], "y_mm": old_pos[1]},
                "new_position": {"x_mm": x_mm, "y_mm": y_mm},
            }, message=f"Component {reference} moved")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to move component: {e}", error_detail=str(e))

    elif operation == "list_components":
        try:
            sch = _require_schematic()
            comps = []
            for comp in sch.components:
                comps.append({
                    "reference": comp.reference,
                    "lib_id": comp.lib_id,
                    "value": comp.value,
                    "position": {"x_mm": comp.position.x, "y_mm": comp.position.y},
                    "footprint": getattr(comp, "footprint", ""),
                })
            return ok({"components": comps, "count": len(comps)})
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to list components: {e}", error_detail=str(e))

    elif operation == "filter_components":
        try:
            sch = _require_schematic()
            comps = list(sch.components)
            if lib_id:
                comps = [c for c in comps if c.lib_id == lib_id]
            if value:
                comps = [c for c in comps if c.value == value]
            if reference:
                comps = [c for c in comps if c.reference == reference]
            return ok({
                "components": [{
                    "reference": c.reference,
                    "lib_id": c.lib_id,
                    "value": c.value,
                    "position": {"x_mm": c.position.x, "y_mm": c.position.y},
                } for c in comps],
                "count": len(comps),
            })
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to filter components: {e}", error_detail=str(e))

    # --- Wires ---
    elif operation == "add_wire":
        if start_x_mm is None or start_y_mm is None or end_x_mm is None or end_y_mm is None:
            return error("add_wire requires start_x_mm, start_y_mm, end_x_mm, end_y_mm")
        try:
            sch = _require_schematic()
            wire_uuid = sch.wires.add(
                start=(start_x_mm, start_y_mm),
                end=(end_x_mm, end_y_mm),
            )
            return ok({
                "uuid": str(wire_uuid),
                "start": {"x_mm": start_x_mm, "y_mm": start_y_mm},
                "end": {"x_mm": end_x_mm, "y_mm": end_y_mm},
            }, message="Wire added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add wire: {e}", error_detail=str(e))

    elif operation == "add_wire_between_pins":
        if not comp1_ref or not pin1 or not comp2_ref or not pin2:
            return error("add_wire_between_pins requires comp1_ref, pin1, comp2_ref, pin2")
        try:
            sch = _require_schematic()
            result = sch.add_wire_between_pins(comp1_ref, pin1, comp2_ref, pin2)
            return ok({
                "connection": f"{comp1_ref}.{pin1} → {comp2_ref}.{pin2}",
                "result": str(result),
            }, message=f"Wired {comp1_ref}.{pin1} to {comp2_ref}.{pin2}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add wire between pins: {e}", error_detail=str(e))

    elif operation == "add_wire_to_pin":
        if x_mm is None or y_mm is None or not reference or not pin_number:
            return error("add_wire_to_pin requires x_mm, y_mm, reference, pin_number")
        try:
            sch = _require_schematic()
            result = sch.add_wire_to_pin((x_mm, y_mm), reference, pin_number)
            return ok({
                "position": {"x_mm": x_mm, "y_mm": y_mm},
                "reference": reference,
                "pin": pin_number,
            }, message=f"Wire added to {reference}.{pin_number}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add wire to pin: {e}", error_detail=str(e))

    # --- Labels ---
    elif operation == "add_label":
        if not text or x_mm is None or y_mm is None:
            return error("add_label requires text, x_mm, y_mm")
        try:
            sch = _require_schematic()
            label_uuid = sch.add_label(
                text=text,
                position=(x_mm, y_mm),
                rotation=rotation_deg,
                size=size_mm,
            )
            return ok({
                "uuid": str(label_uuid),
                "text": text,
                "position": {"x_mm": x_mm, "y_mm": y_mm},
            }, message=f"Label '{text}' added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add label: {e}", error_detail=str(e))

    elif operation == "add_label_to_pin":
        if not reference or not pin_number or not text:
            return error("add_label_to_pin requires reference, pin_number, text")
        try:
            sch = _require_schematic()
            result = sch.add_label_to_pin(reference, pin_number, text)
            return ok({
                "reference": reference,
                "pin": pin_number,
                "text": text,
                "result": str(result),
            }, message=f"Label '{text}' attached to {reference}.{pin_number}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add label to pin: {e}", error_detail=str(e))

    # --- Junctions ---
    elif operation == "add_junction":
        if x_mm is None or y_mm is None:
            return error("add_junction requires x_mm, y_mm")
        try:
            sch = _require_schematic()
            junction_uuid = sch.junctions.add(position=(x_mm, y_mm))
            return ok({
                "uuid": str(junction_uuid),
                "position": {"x_mm": x_mm, "y_mm": y_mm},
            }, message="Junction added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add junction: {e}", error_detail=str(e))

    # --- Sheets ---
    elif operation == "add_sheet":
        if not name or not filename:
            return error("add_sheet requires name and filename")
        try:
            sch = _require_schematic()
            sheet_uuid = sch.sheets.add(
                name=name,
                filename=filename,
                position=(x_mm or 0, y_mm or 0),
                size=(width_mm, height_mm),
            )
            return ok({
                "uuid": str(sheet_uuid),
                "name": name,
                "filename": filename,
                "position": {"x_mm": x_mm or 0, "y_mm": y_mm or 0},
                "size": {"width_mm": width_mm, "height_mm": height_mm},
            }, message=f"Sheet '{name}' added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add sheet: {e}", error_detail=str(e))

    # --- Connectivity ---
    elif operation == "connectivity_check":
        if not comp1_ref or not pin1 or not comp2_ref or not pin2:
            return error("connectivity_check requires comp1_ref, pin1, comp2_ref, pin2")
        try:
            sch = _require_schematic()
            connected = sch.are_pins_connected(comp1_ref, pin1, comp2_ref, pin2)
            return ok({
                "comp1": f"{comp1_ref}.{pin1}",
                "comp2": f"{comp2_ref}.{pin2}",
                "connected": connected,
            })
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Connectivity check failed: {e}", error_detail=str(e))

    elif operation == "get_net_for_pin":
        if not reference or not pin_number:
            return error("get_net_for_pin requires reference and pin_number")
        try:
            sch = _require_schematic()
            net = sch.get_net_for_pin(reference, pin_number)
            if net:
                return ok({
                    "reference": reference,
                    "pin": pin_number,
                    "net_name": net.name,
                    "connected_pins": [{"ref": p.reference, "pin": p.pin_number} for p in net.pins],
                })
            return ok({
                "reference": reference,
                "pin": pin_number,
                "net_name": None,
                "message": "Pin is not connected to any net",
            })
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get net: {e}", error_detail=str(e))

    elif operation == "get_connected_pins":
        if not reference or not pin_number:
            return error("get_connected_pins requires reference and pin_number")
        try:
            sch = _require_schematic()
            connected = sch.get_connected_pins(reference, pin_number)
            return ok({
                "reference": reference,
                "pin": pin_number,
                "connected_pins": [{"reference": ref, "pin": pn} for ref, pn in connected],
                "count": len(connected),
            })
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get connected pins: {e}", error_detail=str(e))

    # --- Component rotation ---
    elif operation == "rotate_component":
        if not reference:
            return error("rotate_component requires reference")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            comp.rotate(rotation_deg)
            return ok({"reference": reference, "rotation_deg": rotation_deg},
                      message=f"Component {reference} rotated by {rotation_deg}°")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to rotate component: {e}", error_detail=str(e))

    # --- Component properties ---
    elif operation == "set_component_property":
        if not reference or not property_name:
            return error("set_component_property requires reference and property_name")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            # Dedicated fields (footprint/value/reference) must use their
            # dedicated setters — generic set_property() only writes to the
            # free-form properties dict, which is not serialized into the file
            # (e.g. Footprint is written as (property "Footprint" ...) from
            # the dedicated comp.footprint attribute).
            dedicated = {
                "footprint": lambda v: setattr(comp, "footprint", v),
                "value": lambda v: setattr(comp, "value", v),
                "reference": lambda v: setattr(comp, "reference", v),
            }
            name_lower = property_name.lower()
            if name_lower in dedicated:
                dedicated[name_lower](property_value)
            else:
                comp.set_property(property_name, property_value)
            return ok({"reference": reference, "property": property_name, "value": property_value},
                      message=f"Property '{property_name}' set on {reference}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to set property: {e}", error_detail=str(e))

    elif operation == "get_component_property":
        if not reference or not property_name:
            return error("get_component_property requires reference and property_name")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            name_lower = property_name.lower()
            dedicated_getters = {
                "footprint": lambda: getattr(comp, "footprint", None),
                "value": lambda: getattr(comp, "value", None),
                "reference": lambda: getattr(comp, "reference", None),
            }
            if name_lower in dedicated_getters:
                val = dedicated_getters[name_lower]()
            else:
                val = comp.get_property(property_name)
            return ok({"reference": reference, "property": property_name, "value": val})
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get property: {e}", error_detail=str(e))

    elif operation == "add_component_property":
        if not reference or not property_name:
            return error("add_component_property requires reference and property_name")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            comp.add_property(property_name, property_value, hidden=hidden)
            return ok({"reference": reference, "property": property_name, "value": property_value, "hidden": hidden},
                      message=f"Property '{property_name}' added to {reference}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add property: {e}", error_detail=str(e))

    elif operation == "remove_component_property":
        if not reference or not property_name:
            return error("remove_component_property requires reference and property_name")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            removed = comp.remove_property(property_name)
            return ok({"reference": reference, "property": property_name, "removed": removed},
                      message=f"Property '{property_name}' removed from {reference}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove property: {e}", error_detail=str(e))

    # --- IC placement helpers ---
    elif operation == "add_ic":
        if not lib_id or not reference:
            return error("add_ic requires lib_id and reference")
        try:
            sch = _require_schematic()
            comp = sch.components.add_ic(lib_id=lib_id, reference=reference,
                                         value=value or reference, pin_number=pin_number or "1",
                                         position=(x_mm or 100.0, y_mm or 100.0))
            return ok({"reference": comp.reference, "lib_id": comp.lib_id,
                        "position": {"x_mm": comp.position.x, "y_mm": comp.position.y}},
                      message=f"IC {reference} added with pin {pin_number or '1'} at ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add IC: {e}", error_detail=str(e))

    elif operation == "add_with_pin_at":
        if not lib_id or not reference or not pin_number:
            return error("add_with_pin_at requires lib_id, reference, pin_number")
        try:
            sch = _require_schematic()
            comp = sch.components.add_with_pin_at(lib_id=lib_id, reference=reference,
                                                   value=value or reference, pin_number=pin_number,
                                                   position=(x_mm or 100.0, y_mm or 100.0))
            return ok({"reference": comp.reference, "lib_id": comp.lib_id, "aligned_pin": pin_number,
                        "position": {"x_mm": comp.position.x, "y_mm": comp.position.y}},
                      message=f"Component {reference} placed with pin {pin_number} at ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add with pin at: {e}", error_detail=str(e))

    elif operation == "get_pins_info":
        if not reference:
            return error("get_pins_info requires reference")
        try:
            sch = _require_schematic()
            pins = sch.components.get_pins_info(reference)
            if pins is None:
                return error(f"Component {reference} not found or has no pins")
            pin_list = []
            for p in pins:
                pin_list.append({"number": getattr(p, "number", ""), "name": getattr(p, "name", ""),
                                 "type": str(getattr(p, "type", ""))})
            return ok({"reference": reference, "pins": pin_list, "count": len(pin_list)})
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get pins info: {e}", error_detail=str(e))

    # --- Remove wire ---
    elif operation == "remove_wire":
        if not uuid:
            return error("remove_wire requires uuid")
        try:
            sch = _require_schematic()
            removed = sch.remove_wire(uuid)
            return ok({"uuid": uuid, "removed": removed},
                      message=f"Wire {uuid} removed" if removed else f"Wire {uuid} not found")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove wire: {e}", error_detail=str(e))

    # --- Hierarchical and global labels ---
    elif operation == "add_hierarchical_label":
        if not text or x_mm is None or y_mm is None:
            return error("add_hierarchical_label requires text, x_mm, y_mm")
        try:
            sch = _require_schematic()
            label_uuid = sch.add_hierarchical_label(text=text, position=(x_mm, y_mm))
            return ok({"uuid": str(label_uuid), "text": text,
                        "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Hierarchical label '{text}' added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add hierarchical label: {e}", error_detail=str(e))

    elif operation == "add_global_label":
        if not text or x_mm is None or y_mm is None:
            return error("add_global_label requires text, x_mm, y_mm")
        try:
            sch = _require_schematic()
            label_uuid = sch.add_global_label(text=text, position=(x_mm, y_mm))
            return ok({"uuid": str(label_uuid), "text": text,
                        "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Global label '{text}' added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add global label: {e}", error_detail=str(e))

    elif operation == "remove_label":
        if not uuid:
            return error("remove_label requires uuid")
        try:
            sch = _require_schematic()
            removed = sch.remove_label(uuid)
            return ok({"uuid": uuid, "removed": removed},
                      message=f"Label {uuid} removed" if removed else f"Label {uuid} not found")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove label: {e}", error_detail=str(e))

    # --- No-connect ---
    elif operation == "add_no_connect":
        if x_mm is None or y_mm is None:
            return error("add_no_connect requires x_mm, y_mm")
        try:
            sch = _require_schematic()
            nc_uuid = sch.no_connects.add(position=(x_mm, y_mm))
            return ok({"uuid": str(nc_uuid), "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"No-connect added at ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add no-connect: {e}", error_detail=str(e))

    # --- Bus entry ---
    elif operation == "add_bus_entry":
        if x_mm is None or y_mm is None:
            return error("add_bus_entry requires x_mm, y_mm")
        try:
            sch = _require_schematic()
            be_uuid = sch.bus_entries.add(position=(x_mm, y_mm), size=(dx_mm, dy_mm))
            return ok({"uuid": str(be_uuid), "position": {"x_mm": x_mm, "y_mm": y_mm},
                        "size": {"dx_mm": dx_mm, "dy_mm": dy_mm}},
                      message=f"Bus entry added at ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add bus entry: {e}", error_detail=str(e))

    # --- Text annotations ---
    elif operation == "add_text":
        if not text or x_mm is None or y_mm is None:
            return error("add_text requires text, x_mm, y_mm")
        try:
            sch = _require_schematic()
            text_uuid = sch.add_text(text=text, position=(x_mm, y_mm), rotation=rotation_deg, size=size_mm)
            return ok({"uuid": str(text_uuid), "text": text,
                        "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Text added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add text: {e}", error_detail=str(e))

    elif operation == "add_text_box":
        if not text or x_mm is None or y_mm is None:
            return error("add_text_box requires text, x_mm, y_mm")
        try:
            sch = _require_schematic()
            tb_uuid = sch.add_text_box(text=text, position=(x_mm, y_mm), size=(width_mm, height_mm))
            return ok({"uuid": str(tb_uuid), "text": text,
                        "position": {"x_mm": x_mm, "y_mm": y_mm},
                        "size": {"width_mm": width_mm, "height_mm": height_mm}},
                      message=f"Text box added")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add text box: {e}", error_detail=str(e))

    elif operation == "remove_text":
        if not uuid:
            return error("remove_text requires uuid")
        try:
            sch = _require_schematic()
            removed = sch.texts.remove(uuid)
            return ok({"uuid": uuid, "removed": removed},
                      message=f"Text {uuid} removed" if removed else f"Text {uuid} not found")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove text: {e}", error_detail=str(e))

    # --- Sheet pin and remove sheet ---
    elif operation == "add_sheet_pin":
        if not uuid or not text:
            return error("add_sheet_pin requires uuid (sheet UUID) and text (pin name)")
        try:
            sch = _require_schematic()
            pin_uuid = sch.add_sheet_pin(sheet_uuid=uuid, name=text, position=(x_mm or 0, y_mm or 0))
            return ok({"uuid": str(pin_uuid), "sheet_uuid": uuid, "name": text},
                      message=f"Sheet pin '{text}' added to sheet {uuid}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add sheet pin: {e}", error_detail=str(e))

    elif operation == "remove_sheet":
        if not uuid:
            return error("remove_sheet requires uuid")
        try:
            sch = _require_schematic()
            removed = sch.remove_sheet(uuid)
            return ok({"uuid": uuid, "removed": removed},
                      message=f"Sheet {uuid} removed" if removed else f"Sheet {uuid} not found")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove sheet: {e}", error_detail=str(e))

    # --- Metadata ---
    elif operation == "set_title_block":
        try:
            sch = _require_schematic()
            sch.set_title_block(title=title or None, date=date_str or None, rev=rev or None, company=company or None)
            return ok({"title": title, "date": date_str, "rev": rev, "company": company},
                      message="Title block updated")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to set title block: {e}", error_detail=str(e))

    elif operation == "set_paper_size":
        if not paper:
            return error("set_paper_size requires paper")
        try:
            sch = _require_schematic()
            sch.set_paper_size(paper)
            return ok({"paper": paper}, message=f"Paper size set to {paper}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to set paper size: {e}", error_detail=str(e))

    # --- Validation ---
    elif operation == "get_validation":
        try:
            sch = _require_schematic()
            summary = sch.get_validation_summary()
            return ok({"validation": summary})
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get validation: {e}", error_detail=str(e))

    # --- Additional operations ---
    elif operation == "auto_route_pins":
        if not comp1_ref or not pin1 or not comp2_ref or not pin2:
            return error("auto_route_pins requires comp1_ref, pin1, comp2_ref, pin2")
        try:
            sch = _require_schematic()
            result = sch.auto_route_pins(comp1_ref, pin1, comp2_ref, pin2)
            return ok({"connection": f"{comp1_ref}.{pin1} → {comp2_ref}.{pin2}", "result": str(result)},
                      message=f"Auto-routed {comp1_ref}.{pin1} to {comp2_ref}.{pin2}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to auto-route: {e}", error_detail=str(e))

    elif operation == "connect_pins_with_wire":
        if not comp1_ref or not pin1 or not comp2_ref or not pin2:
            return error("connect_pins_with_wire requires comp1_ref, pin1, comp2_ref, pin2")
        try:
            sch = _require_schematic()
            result = sch.connect_pins_with_wire(comp1_ref, pin1, comp2_ref, pin2)
            return ok({"connection": f"{comp1_ref}.{pin1} → {comp2_ref}.{pin2}", "result": str(result)},
                      message=f"Connected {comp1_ref}.{pin1} to {comp2_ref}.{pin2}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to connect pins: {e}", error_detail=str(e))

    elif operation == "get_statistics":
        try:
            sch = _require_schematic()
            stats = sch.get_statistics()
            return ok({"statistics": stats})
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to get statistics: {e}", error_detail=str(e))

    elif operation == "export_to_python":
        try:
            sch = _require_schematic()
            code = sch.export_to_python(output_path or "test_results/exported_schematic.py")
            return ok({"python_code": str(code)[:5000]}, message="Schematic exported as Python code")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to export: {e}", error_detail=str(e))

    elif operation == "backup":
        try:
            sch = _require_schematic()
            backup_path = sch.backup()
            return ok({"backup_path": str(backup_path)}, message=f"Backup created at {backup_path}")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to backup: {e}", error_detail=str(e))

    elif operation == "translate_component":
        if not reference:
            return error("translate_component requires reference")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            comp.translate(dx_mm, dy_mm)
            return ok({"reference": reference, "dx_mm": dx_mm, "dy_mm": dy_mm},
                      message=f"Component {reference} translated by ({dx_mm}, {dy_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to translate: {e}", error_detail=str(e))

    elif operation == "align_pin":
        if not reference or not pin_number or x_mm is None or y_mm is None:
            return error("align_pin requires reference, pin_number, x_mm, y_mm")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            comp.align_pin(pin_number, (x_mm, y_mm))
            return ok({"reference": reference, "pin": pin_number, "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Pin {pin_number} of {reference} aligned to ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to align pin: {e}", error_detail=str(e))

    elif operation == "update_from_library":
        if not reference:
            return error("update_from_library requires reference")
        try:
            sch = _require_schematic()
            comp = sch.components.get(reference)
            if comp is None:
                return error(f"Component {reference} not found")
            updated = comp.update_from_library()
            return ok({"reference": reference, "updated": updated},
                      message=f"Component {reference} updated from library")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to update from library: {e}", error_detail=str(e))

    elif operation == "add_rectangle":
        if x_mm is None or y_mm is None:
            return error("add_rectangle requires x_mm, y_mm")
        try:
            sch = _require_schematic()
            rect_uuid = sch.add_rectangle(
                start=(x_mm, y_mm),
                end=(x_mm + width_mm, y_mm + height_mm),
            )
            return ok({"uuid": str(rect_uuid), "position": {"x_mm": x_mm, "y_mm": y_mm},
                        "size": {"width_mm": width_mm, "height_mm": height_mm}},
                      message=f"Rectangle added at ({x_mm}, {y_mm})")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to add rectangle: {e}", error_detail=str(e))

    elif operation == "remove_rectangle":
        if not uuid:
            return error("remove_rectangle requires uuid")
        try:
            sch = _require_schematic()
            removed = sch.remove_rectangle(uuid)
            return ok({"uuid": uuid, "removed": removed},
                      message=f"Rectangle {uuid} removed" if removed else f"Rectangle {uuid} not found")
        except RuntimeError as e:
            return error(str(e))
        except Exception as e:
            return error(f"Failed to remove rectangle: {e}", error_detail=str(e))

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
