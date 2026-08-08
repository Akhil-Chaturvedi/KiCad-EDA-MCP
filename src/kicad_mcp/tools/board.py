"""
kicad_board router — PCB editing via IPC API (requires running KiCad).

Operations: get_info, get_footprints, get_pads, get_tracks, get_vias, get_zones,
get_nets, get_shapes, get_text, get_dimensions, get_stackup, get_design_rules,
get_connected_items, hit_test, save, save_as, revert, refill_zones,
import_netlist, create_items, update_items, remove_items, begin_commit,
push_commit, drop_commit, get_selection, add_to_selection, clear_selection.
"""

from __future__ import annotations

import logging
from typing import Any

from .. import config
from ..framework import check_mutation_allowed, error, mutation_blocked, ok, router
from ..serializers import (
    serialize_footprint,
    serialize_net,
    serialize_pad,
    serialize_stackup,
    serialize_title_block,
    serialize_track,
    serialize_via,
    serialize_zone,
)
from ..serializers.board_items import (
    ITEM_CREATION_HELP,
    make_track,
    make_via,
    make_footprint_instance,
    make_zone,
    make_board_text,
    make_board_shape_line,
    make_board_shape_circle,
    make_board_shape_rect,
    parse_item_descriptors,
)

logger = logging.getLogger(__name__)

OPERATIONS = {
    "get_info": "Get board summary: name, layer count, footprint count, net count. No params.",
    "get_footprints": "List all footprints on the board. Params: limit.",
    "get_pads": "List all pads (optionally filtered by net or footprint). Params: limit, net_name, reference.",
    "get_tracks": "List all tracks and arc tracks. Params: limit.",
    "get_vias": "List all vias. Params: limit.",
    "get_zones": "List all zones. Params: limit.",
    "get_nets": "List all nets (optionally filtered by netclass). Params: limit, netclass_filter.",
    "get_shapes": "List all graphic shapes. Params: limit.",
    "get_text": "List all text objects. Params: limit.",
    "get_dimensions": "List all dimension objects. Params: limit.",
    "get_stackup": "Get the board layer stackup. No params.",
    "get_design_rules": "Get board design rules. No params.",
    "get_connected_items": "Get items copper-connected to a given item. Params: item_id, limit.",
    "hit_test": "Hit-test a position on the board. Params: x_mm, y_mm.",
    "get_as_string": "Get the board as a raw KiCad file format string. No params.",
    "save": "Save the board. No params.",
    "save_as": "Save the board to a new file. Params: filename.",
    "revert": "Revert the board to last saved state. Params: force (required).",
    "refill_zones": "Refill all zones. Params: block.",
    "import_netlist": "Import a netlist from schematic. Params: netlist_path, dry_run.",
    "create_items": "Create new board items from JSON descriptors. Params: items (list of item dicts). Requires mutations.",
    "update_items": "Update existing board items. Params: items (list of update dicts with id). Requires mutations.",
    "remove_items": "Remove board items by ID. Params: item_ids. Requires mutations.",
    "begin_commit": "Begin a commit transaction. No params.",
    # NOTE: push_commit and drop_commit are disabled due to kipy/protobuf 5.x
    # incompatibility ("No positional arguments allowed" error).  Board write
    # operations (add_track, add_via, place_footprint, etc.) auto-commit, so
    # explicit commit management is not required for normal use.
    # "push_commit": "Push (finalize) a commit. Params: commit_id, message.",
    # "drop_commit": "Drop (cancel) a commit. Params: commit_id.",
    "get_selection": "Get currently selected items. Params: limit.",
    "add_to_selection": "Add items to selection. Params: item_ids.",
    "clear_selection": "Clear the current selection. No params.",
    "expand_text_variables": "Expand KiCad text variables in a string. Params: text.",
    # --- High-level convenience operations ---
    "add_track": "Add a copper track. Params: start_x_mm, start_y_mm, end_x_mm, end_y_mm, width_mm, layer, net_name. Requires mutations.",
    "add_via": "Add a via. Params: x_mm, y_mm, drill_mm, size_mm, net_name, via_type. Requires mutations.",
    "place_footprint": "Place a footprint from library. Params: lib_id, reference, value, x_mm, y_mm, rotation_deg, layer. Requires mutations.",
    "add_zone": "Add a copper zone. Params: boundary (list of [x,y]), layer, net_name, fill_mode. Requires mutations.",
    "add_board_text": "Add text to board. Params: text, x_mm, y_mm, layer, size_mm, rotation_deg. Requires mutations.",
    # --- Footprint mutations (kipilot pattern: get → modify → update_items) ---
    "move_footprint": "Move a footprint to a new position. Params: reference, x_mm, y_mm. Requires mutations.",
    "rotate_footprint": "Rotate a footprint to an absolute angle. Params: reference, rotation_deg. Requires mutations.",
    "flip_footprint": "Flip a footprint to the opposite board side. Params: reference. Requires mutations.",
    # --- Track/via mutations ---
    # NOTE: edit_track and edit_via are disabled due to kipy/protobuf 5.x
    # incompatibility ("No positional arguments allowed" from get_items_by_id).
    # Same root cause as push_commit. Will be re-enabled when kipy supports
    # protobuf 5.x.
    # "edit_track": "Update track properties (width, net, layer). Params: item_id, width_mm, net_name, layer. Requires mutations.",
    # "edit_via": "Update via properties (size, drill, net). Params: item_id, size_mm, drill_mm, net_name. Requires mutations.",
    # --- Board metadata ---
    "set_board_title_block": "Set board title block info. Params: title, date_str, rev, company. Requires mutations.",
    "set_board_origin": "Set board origin (grid or drill/place). Params: origin_type, x_mm, y_mm. Requires mutations.",
    "set_enabled_layers": "Enable specific board layers. Params: layers (list of layer names). Requires mutations.",
    # --- Item locking ---
    # NOTE: lock_items and unlock_items are disabled due to kipy/protobuf 5.x
    # incompatibility ("No positional arguments allowed" from get_items_by_id).
    # "lock_items": "Lock board items. Params: item_ids. Requires mutations.",
    # "unlock_items": "Unlock board items. Params: item_ids. Requires mutations.",
    # --- Convenience ---
    "add_mounting_hole": "Add a mounting hole (M2.5/M3/etc). Params: x_mm, y_mm, size_mm (drill diameter), reference. Requires mutations.",
    "edit_board_outline": "Add board outline segments on Edge.Cuts. Params: boundary (list of [x,y]), shape (rect/polygon). Requires mutations.",
    "interactive_move": "Trigger interactive move in GUI. Params: item_ids.",
    "get_items_by_net": "Get all items connected to a net. Params: net_name.",
    # --- Additional queries and GUI controls ---
    "get_items_by_netclass": "Get all items in a net class. Params: netclass_filter.",
    "get_netclass_for_nets": "Get the net class for one or more nets. Params: net_name.",
    "get_groups": "List all groups on the board. Params: limit.",
    # NOTE: get_item_bounding_box is disabled due to kipy/protobuf 5.x
    # incompatibility ("No positional arguments allowed" from get_items_by_id).
    # "get_item_bounding_box": "Get bounding box of an item. Params: item_id.",
    "get_visible_layers": "Get currently visible layers in the GUI. No params.",
    "set_visible_layers": "Set which layers are visible in the GUI. Params: layers (list of layer names).",
    "get_active_layer": "Get the currently active layer in the GUI. No params.",
    "set_active_layer": "Set the active layer in the GUI. Params: layer.",
    "remove_from_selection": "Remove items from the current selection. Params: item_ids.",
    "get_graphics_defaults": "Get default graphics properties per layer class. No params.",
    "get_layer_name": "Get the user-visible name of a layer. Params: layer.",
}


def _get_board():
    """Get the board from IPC, ensuring KiCad is running."""
    from ..backends.ipc_backend import get_board

    return get_board()


def _need_board():
    """Get board or return error dict."""
    board = _get_board()
    if board is None:
        return None, error(
            "No board open in KiCad, or IPC API unavailable. "
            "Ensure KiCad is running with a PCB open and IPC enabled."
        )
    return board, None


@router("kicad_board", "PCB editing via IPC API (requires running KiCad with a board open). All mutations support dry_run.", OPERATIONS)
async def kicad_board(
    operation: str,
    limit: int = config.DEFAULT_LIMIT,
    net_name: str | None = None,
    reference: str | None = None,
    netclass_filter: str | None = None,
    item_id: str | None = None,
    item_ids: list[str] | None = None,
    x_mm: float | None = None,
    y_mm: float | None = None,
    start_x_mm: float | None = None,
    start_y_mm: float | None = None,
    end_x_mm: float | None = None,
    end_y_mm: float | None = None,
    width_mm: float | None = None,
    drill_mm: float | None = None,
    size_mm: float | None = None,
    via_type: str = "through",
    lib_id: str | None = None,
    rotation_deg: float = 0.0,
    boundary: list[list[float]] | None = None,
    fill_mode: str = "solid",
    line_width_mm: float = 0.12,
    layer: str | None = None,
    filename: str | None = None,
    netlist_path: str | None = None,
    commit_id: str | None = None,
    message: str | None = None,
    items: list[dict] | None = None,
    text: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    block: bool = True,
    # New PCB mutation params
    origin_type: str = "grid",
    layers: list[str] | None = None,
    shape: str = "rect",
    date_str: str | None = None,
    rev: str | None = None,
    company: str | None = None,
) -> dict[str, Any]:
    """Board operations router via IPC API."""
    board, err = _need_board()
    if err:
        return err

    # --- Read operations ---
    if operation == "get_info":
        try:
            footprints = board.get_footprints()
            nets = board.get_nets()
            return ok({
                "name": board.name,
                "footprint_count": len(list(footprints)),
                "net_count": len(list(nets)),
                "copper_layers": board.get_copper_layer_count(),
            })
        except Exception as e:
            return error(f"Failed to get board info: {e}", error_detail=str(e))

    elif operation == "get_footprints":
        try:
            fps = list(board.get_footprints())[:limit]
            return ok({"footprints": [serialize_footprint(fp) for fp in fps], "count": len(fps)})
        except Exception as e:
            return error(f"Failed to get footprints: {e}", error_detail=str(e))

    elif operation == "get_pads":
        try:
            pads = list(board.get_pads())
            if net_name:
                pads = [
                    p for p in pads
                    if (getattr(p.net, "name", "") if hasattr(p, "net") else "") == net_name
                ]
            if reference:
                refs = {reference}
                fps = [fp for fp in board.get_footprints()
                       if getattr(fp.reference_field.text, "value", "") == reference]
                pads = [p for p in pads if any(getattr(p, "parent", None) is fp for fp in fps)] if fps else pads
            pads = pads[:limit]
            return ok({"pads": [serialize_pad(p) for p in pads], "count": len(pads)})
        except Exception as e:
            return error(f"Failed to get pads: {e}", error_detail=str(e))

    elif operation == "get_tracks":
        try:
            tracks = list(board.get_tracks())[:limit]
            return ok({"tracks": [serialize_track(t) for t in tracks], "count": len(tracks)})
        except Exception as e:
            return error(f"Failed to get tracks: {e}", error_detail=str(e))

    elif operation == "get_vias":
        try:
            vias = list(board.get_vias())[:limit]
            return ok({"vias": [serialize_via(v) for v in vias], "count": len(vias)})
        except Exception as e:
            return error(f"Failed to get vias: {e}", error_detail=str(e))

    elif operation == "get_zones":
        try:
            zones = list(board.get_zones())[:limit]
            return ok({"zones": [serialize_zone(z) for z in zones], "count": len(zones)})
        except Exception as e:
            return error(f"Failed to get zones: {e}", error_detail=str(e))

    elif operation == "get_nets":
        try:
            nets = list(board.get_nets(netclass_filter))[:limit]
            return ok({"nets": [serialize_net(n) for n in nets], "count": len(nets)})
        except Exception as e:
            return error(f"Failed to get nets: {e}", error_detail=str(e))

    elif operation == "get_shapes":
        try:
            shapes = list(board.get_shapes())[:limit]
            return ok({
                "count": len(shapes),
                "shapes": [{"id": str(getattr(s, "id", "")), "layer": getattr(s, "layer", 0)}
                           for s in shapes],
            })
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "get_text":
        try:
            texts = list(board.get_text())[:limit]
            return ok({
                "count": len(texts),
                "texts": [{"id": str(getattr(t, "id", "")),
                           "text": str(getattr(getattr(t, "text", None), "value", getattr(t, "text", ""))),
                           "layer": getattr(t, "layer", 0)}
                          for t in texts],
            })
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "get_dimensions":
        try:
            dims = list(board.get_dimensions())[:limit]
            return ok({
                "count": len(dims),
                "dimensions": [{"id": str(getattr(d, "id", ""))} for d in dims],
            })
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "get_stackup":
        try:
            stackup = board.get_stackup()
            return ok(serialize_stackup(stackup))
        except Exception as e:
            return error(f"Failed to get stackup: {e}", error_detail=str(e))

    elif operation == "get_design_rules":
        # kipy's Board does not expose a single get_design_rules() method
        # (it was assumed but never existed). Assemble a useful rules summary
        # from the APIs that ARE available: graphics defaults, copper-layer
        # count, and net-class constraints from the project.
        try:
            data: dict[str, Any] = {"rules": {}}

            # 1) Try a native method first (future-proof for other kipy versions)
            native = getattr(board, "get_design_rules", None)
            if callable(native):
                try:
                    data["rules"]["native"] = str(native())
                except Exception:
                    pass

            # 2) Graphics defaults (line/text sizes per layer graphics class)
            try:
                gd = board.get_graphics_defaults()
                defaults = {}
                for key, val in gd.items():
                    entry = {
                        a: str(getattr(val, a))
                        for a in ("line_thickness", "text", "layer")
                        if hasattr(val, a)
                    }
                    defaults[str(key)] = entry or str(val)
                data["rules"]["graphics_defaults"] = defaults
            except Exception as e:
                data["rules"]["graphics_defaults_error"] = str(e)

            # 3) Copper layer count + thickness
            try:
                data["rules"]["copper_layers"] = board.get_copper_layer_count()
            except Exception:
                pass

            # 4) Net-class constraints (clearance / track / via) from the project
            try:
                from ..backends.ipc_backend import get_project
                proj = get_project()
                if proj is not None:
                    nc_text = str(proj.get_net_classes())
                    data["rules"]["net_classes"] = nc_text
            except Exception as e:
                data["rules"]["net_classes_error"] = str(e)

            return ok(data)
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "get_connected_items":
        if not item_id:
            return error("get_connected_items requires item_id")
        try:
            from kipy.common_types import KIID

            items = list(board.get_connected_items(KIID(item_id)))[:limit]
            return ok({"connected_count": len(items)})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "hit_test":
        if x_mm is None or y_mm is None:
            return error("hit_test requires x_mm and y_mm")
        # The IPC hit_test signature is hit_test(item, position, tolerance) -> bool,
        # i.e. it tests a *specific* item. To answer "what is at (x, y)?" we iterate
        # the common board collections and test each one against the point.
        try:
            from kipy.geometry import Vector2

            pos = Vector2.from_xy_mm(float(x_mm), float(y_mm))
            matches: list[dict[str, Any]] = []

            def _label(item: Any, **extra: Any) -> dict[str, Any]:
                d: dict[str, Any] = {"id": str(getattr(item, "id", ""))}
                d.update(extra)
                return d

            for fp in board.get_footprints():
                try:
                    if board.hit_test(fp, pos):
                        matches.append(_label(fp, type="footprint", reference=getattr(fp, "reference", "")))
                except Exception:
                    continue
            for tr in board.get_tracks():
                try:
                    if board.hit_test(tr, pos):
                        matches.append(_label(tr, type="track"))
                except Exception:
                    continue
            for via in board.get_vias():
                try:
                    if board.hit_test(via, pos):
                        matches.append(_label(via, type="via"))
                except Exception:
                    continue
            for pad in board.get_pads():
                try:
                    if board.hit_test(pad, pos):
                        matches.append(_label(pad, type="pad", number=getattr(pad, "number", "")))
                except Exception:
                    continue

            return ok({
                "position": {"x_mm": float(x_mm), "y_mm": float(y_mm)},
                "hit_count": len(matches),
                "items": matches[:50],
            })
        except Exception as e:
            return error(f"hit_test failed: {e}", error_detail=str(e))

    elif operation == "get_as_string":
        try:
            return ok({"board_string": board.get_as_string()[:5000]})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "expand_text_variables":
        if text is None:
            return error("expand_text_variables requires text")
        try:
            return ok({"expanded": board.expand_text_variables(text)})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    # --- Selection operations (NOT board mutations — must work in read-only mode) ---
    elif operation == "get_selection":
        try:
            sel = list(board.get_selection())[:limit]
            return ok({"selection_count": len(sel)})
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    elif operation == "add_to_selection":
        return ok({"message": "Selection modification requires IPC item references"})

    elif operation == "clear_selection":
        try:
            board.clear_selection()
            return ok(message="Selection cleared")
        except Exception as e:
            return error(f"Failed: {e}", error_detail=str(e))

    # --- Mutation operations (gated) ---
    mut_check = check_mutation_allowed(operation, dry_run=dry_run, force=force)
    if mut_check:
        return mut_check

    if dry_run:
        return ok({"dry_run": True, "operation": operation, "message": f"Would perform: {operation}"})

    if operation == "save":
        try:
            board.save()
            return ok(message="Board saved")
        except Exception as e:
            return error(f"Save failed: {e}", error_detail=str(e))

    elif operation == "save_as":
        if not filename:
            return error("save_as requires filename")
        try:
            board.save_as(filename)
            return ok({"filename": filename}, message="Board saved as")
        except Exception as e:
            return error(f"save_as failed: {e}", error_detail=str(e))

    elif operation == "revert":
        if not force:
            return error("revert requires force=true (destructive operation)")
        try:
            board.revert()
            return ok(message="Board reverted to last saved state")
        except Exception as e:
            return error(f"revert failed: {e}", error_detail=str(e))

    elif operation == "refill_zones":
        try:
            board.refill_zones(block=block)
            return ok(message="Zones refilled")
        except Exception as e:
            return error(f"refill_zones failed: {e}", error_detail=str(e))

    elif operation == "import_netlist":
        if not netlist_path:
            return error("import_netlist requires netlist_path")
        try:
            result = board.import_netlist(netlist_path, dry_run=dry_run)
            return ok({
                "error_count": result.error_count,
                "warning_count": result.warning_count,
                "new_footprint_count": result.new_footprint_count,
                "report": result.report[:2000],
            })
        except Exception as e:
            return error(f"import_netlist failed: {e}", error_detail=str(e))

    elif operation == "create_items":
        if not items:
            return error("create_items requires 'items' parameter (list of item descriptors)")
        try:
            kipy_items = parse_item_descriptors(items)
            if not kipy_items:
                return error("No valid items to create")
            created = board.create_items(kipy_items)
            return ok({
                "created_count": len(created),
                "created_ids": [str(item.id) for item in created],
            }, message=f"Created {len(created)} item(s)")
        except Exception as e:
            return error(f"create_items failed: {e}", error_detail=str(e))

    elif operation == "update_items":
        if not items:
            return error("update_items requires 'items' parameter (list of update dicts)")
        try:
            # items should be a list of dicts with "id" and update fields
            # We need to get existing items, modify them, then call update_items
            from kipy.common_types import KIID

            modified_items = []
            updated_ids = []
            for update_desc in items:
                item_id_str = update_desc.get("id")
                if not item_id_str:
                    continue
                # Get the existing item by ID
                existing_list = board.get_items_by_id(KIID(item_id_str))
                if not existing_list:
                    logger.warning("Item %s not found, skipping", item_id_str)
                    continue
                existing_item = existing_list[0]
                # Apply updates from the descriptor
                if "layer" in update_desc:
                    from ..serializers.board_items import _make_board_layer
                    existing_item.layer = _make_board_layer(update_desc["layer"])
                if "net_name" in update_desc and hasattr(existing_item, "net"):
                    from ..serializers.board_items import _make_net
                    existing_item.net = _make_net(update_desc["net_name"])
                if "width_mm" in update_desc and hasattr(existing_item, "width"):
                    from ..utils.units import mm_to_nm
                    existing_item.width = mm_to_nm(update_desc["width_mm"])
                if "position" in update_desc and hasattr(existing_item, "position"):
                    from ..serializers.board_items import _make_vector2
                    pos = update_desc["position"]
                    existing_item.position = _make_vector2(pos[0], pos[1])
                if "value" in update_desc and hasattr(existing_item, "value"):
                    existing_item.value = update_desc["value"]
                modified_items.append(existing_item)
                updated_ids.append(item_id_str)

            if not modified_items:
                return ok({"updated_count": 0, "message": "No items matched for update"})

            # Call update_items on the board with the modified items
            result = board.update_items(modified_items)
            return ok({
                "updated_count": len(updated_ids),
                "updated_ids": updated_ids,
            }, message=f"Updated {len(updated_ids)} item(s)")
        except Exception as e:
            return error(f"update_items failed: {e}", error_detail=str(e))

    elif operation == "add_track":
        if start_x_mm is None or start_y_mm is None or end_x_mm is None or end_y_mm is None:
            return error("add_track requires start_x_mm, start_y_mm, end_x_mm, end_y_mm")
        try:
            track = make_track(
                start_x_mm=start_x_mm, start_y_mm=start_y_mm,
                end_x_mm=end_x_mm, end_y_mm=end_y_mm,
                width_mm=width_mm or 0.25,
                layer=layer or "F.Cu",
                net_name=net_name or "",
            )
            created = board.create_items(track)
            return ok({
                "id": str(created[0].id) if created else None,
                "start": {"x_mm": start_x_mm, "y_mm": start_y_mm},
                "end": {"x_mm": end_x_mm, "y_mm": end_y_mm},
                "width_mm": width_mm or 0.25,
                "layer": layer or "F.Cu",
                "net": net_name or "",
            }, message="Track added")
        except Exception as e:
            return error(f"add_track failed: {e}", error_detail=str(e))

    elif operation == "add_via":
        if x_mm is None or y_mm is None:
            return error("add_via requires x_mm and y_mm")
        try:
            via = make_via(
                x_mm=x_mm, y_mm=y_mm,
                drill_mm=drill_mm or 0.3,
                size_mm=size_mm or 0.6,
                net_name=net_name or "",
                via_type=via_type,
            )
            created = board.create_items(via)
            return ok({
                "id": str(created[0].id) if created else None,
                "position": {"x_mm": x_mm, "y_mm": y_mm},
                "drill_mm": drill_mm or 0.3,
                "size_mm": size_mm or 0.6,
                "net": net_name or "",
                "via_type": via_type,
            }, message="Via added")
        except Exception as e:
            return error(f"add_via failed: {e}", error_detail=str(e))

    elif operation == "place_footprint":
        if not lib_id or not reference:
            return error("place_footprint requires lib_id and reference")
        try:
            fp = make_footprint_instance(
                lib_id=lib_id,
                reference=reference,
                value=text or "",
                x_mm=x_mm or 0.0,
                y_mm=y_mm or 0.0,
                rotation_deg=rotation_deg,
                layer=layer or "F.Cu",
            )
            created = board.create_items(fp)
            return ok({
                "id": str(created[0].id) if created else None,
                "lib_id": lib_id,
                "reference": reference,
                "value": text or "",
                "position": {"x_mm": x_mm or 0, "y_mm": y_mm or 0},
                "rotation_deg": rotation_deg,
                "layer": layer or "F.Cu",
            }, message=f"Footprint {reference} placed")
        except Exception as e:
            return error(f"place_footprint failed: {e}", error_detail=str(e))

    elif operation == "add_zone":
        if not boundary:
            return error("add_zone requires boundary (list of [x, y] coordinate pairs)")
        try:
            zone = make_zone(
                boundary_points=boundary,
                layer=layer or "F.Cu",
                net_name=net_name or "",
                fill_mode=fill_mode,
            )
            created = board.create_items(zone)
            return ok({
                "id": str(created[0].id) if created else None,
                "layer": layer or "F.Cu",
                "net": net_name or "",
                "fill_mode": fill_mode,
                "boundary_point_count": len(boundary),
            }, message="Zone added")
        except Exception as e:
            return error(f"add_zone failed: {e}", error_detail=str(e))

    elif operation == "add_board_text":
        if not text or x_mm is None or y_mm is None:
            return error("add_board_text requires text, x_mm, y_mm")
        try:
            bt = make_board_text(
                text=text,
                x_mm=x_mm, y_mm=y_mm,
                layer=layer or "F.SilkS",
                size_mm=size_mm or 1.0,
                rotation_deg=rotation_deg,
            )
            created = board.create_items(bt)
            return ok({
                "id": str(created[0].id) if created else None,
                "text": text,
                "position": {"x_mm": x_mm, "y_mm": y_mm},
                "layer": layer or "F.SilkS",
                "size_mm": size_mm or 1.0,
            }, message="Board text added")
        except Exception as e:
            return error(f"add_board_text failed: {e}", error_detail=str(e))

    elif operation == "remove_items":
        if not item_ids:
            return error("remove_items requires item_ids")
        try:
            from kipy.common_types import KIID

            kiids = [KIID(i) for i in item_ids]
            board.remove_items_by_id(kiids)
            return ok({"removed": len(kiids)}, message=f"Removed {len(kiids)} item(s)")
        except Exception as e:
            return error(f"remove_items failed: {e}", error_detail=str(e))

    elif operation == "begin_commit":
        try:
            commit = board.begin_commit()
            # Extract the clean UUID string from the protobuf KIID field.
            # str(commit.id) returns 'value: "uuid"' (protobuf text format),
            # but we need just the UUID for round-tripping through push_commit.
            cid = getattr(commit.id, "value", str(commit.id))
            return ok({"commit_id": cid})
        except Exception as e:
            return error(f"begin_commit failed: {e}", error_detail=str(e))

    # NOTE: push_commit and drop_commit are disabled due to kipy/protobuf 5.x
    # incompatibility.  The kipy library's internal gRPC calls trigger
    # "No positional arguments allowed" errors with protobuf >= 5.x.
    # Board write operations auto-commit, so explicit commit management
    # is not needed for normal use.
    #
    # elif operation == "push_commit":
    #     ...
    # elif operation == "drop_commit":
    #     ...
    elif operation in ("push_commit", "drop_commit"):
        return error(
            "push_commit/drop_commit are disabled due to kipy/protobuf 5.x "
            "incompatibility. Board operations auto-commit without explicit "
            "commit management."
        )

    # NOTE: get_selection / add_to_selection / clear_selection are handled earlier
    # (before the mutation gate) because they are not board mutations. The
    # duplicate handlers that used to live here were unreachable dead code
    # (BUG-32) and have been removed.

    # --- Footprint mutations (get → modify → update_items) ---
    elif operation == "move_footprint":
        if not reference or x_mm is None or y_mm is None:
            return error("move_footprint requires reference, x_mm, y_mm")
        try:
            from ..serializers.board_items import _make_vector2
            footprints = list(board.get_footprints())
            fp = next((f for f in footprints
                       if getattr(f.reference_field.text, "value", "") == reference), None)
            if not fp:
                return error(f"Footprint {reference} not found")
            fp.position = _make_vector2(x_mm, y_mm)
            board.update_items([fp])
            return ok({"reference": reference, "new_position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Footprint {reference} moved to ({x_mm}, {y_mm})")
        except Exception as e:
            return error(f"move_footprint failed: {e}", error_detail=str(e))

    elif operation == "rotate_footprint":
        if not reference:
            return error("rotate_footprint requires reference")
        try:
            footprints = list(board.get_footprints())
            fp = next((f for f in footprints
                       if getattr(f.reference_field.text, "value", "") == reference), None)
            if not fp:
                return error(f"Footprint {reference} not found")
            # Set orientation - kipy uses an Angle wrapper
            try:
                fp.orientation.value_degrees = rotation_deg
            except (AttributeError, TypeError):
                fp.orientation = rotation_deg
            board.update_items([fp])
            return ok({"reference": reference, "rotation_deg": rotation_deg},
                      message=f"Footprint {reference} rotated to {rotation_deg}°")
        except Exception as e:
            return error(f"rotate_footprint failed: {e}", error_detail=str(e))

    elif operation == "flip_footprint":
        if not reference:
            return error("flip_footprint requires reference")
        try:
            from kipy.board import BoardLayer
            footprints = list(board.get_footprints())
            fp = next((f for f in footprints
                       if getattr(f.reference_field.text, "value", "") == reference), None)
            if not fp:
                return error(f"Footprint {reference} not found")
            # Flip layer: F.Cu ↔ B.Cu
            current_layer = getattr(fp, "layer", BoardLayer.BL_F_Cu)
            if current_layer == BoardLayer.BL_F_Cu:
                fp.layer = BoardLayer.BL_B_Cu
            else:
                fp.layer = BoardLayer.BL_F_Cu
            board.update_items([fp])
            new_side = "B.Cu" if fp.layer == BoardLayer.BL_B_Cu else "F.Cu"
            return ok({"reference": reference, "new_layer": new_side},
                      message=f"Footprint {reference} flipped to {new_side}")
        except Exception as e:
            return error(f"flip_footprint failed: {e}", error_detail=str(e))

    # --- Track/via mutations ---
    elif operation == "edit_track":
        if not item_id:
            return error("edit_track requires item_id")
        try:
            from kipy.common_types import KIID
            existing = board.get_items_by_id(KIID(item_id))
            if not existing:
                return error(f"Track {item_id} not found")
            track = existing[0]
            if width_mm is not None:
                from ..utils.units import mm_to_nm
                track.width = mm_to_nm(width_mm)
            if net_name:
                from ..serializers.board_items import _make_net
                track.net = _make_net(net_name)
            if layer:
                from ..serializers.board_items import _make_board_layer
                track.layer = _make_board_layer(layer)
            board.update_items([track])
            return ok({"item_id": item_id, "updated": True},
                      message=f"Track {item_id} updated")
        except Exception as e:
            return error(f"edit_track failed: {e}", error_detail=str(e))

    elif operation == "edit_via":
        if not item_id:
            return error("edit_via requires item_id")
        try:
            from kipy.common_types import KIID
            existing = board.get_items_by_id(KIID(item_id))
            if not existing:
                return error(f"Via {item_id} not found")
            via = existing[0]
            if size_mm is not None:
                from ..utils.units import mm_to_nm
                via.size = mm_to_nm(size_mm)
            if drill_mm is not None:
                from ..utils.units import mm_to_nm
                via.drill = mm_to_nm(drill_mm)
            if net_name:
                from ..serializers.board_items import _make_net
                via.net = _make_net(net_name)
            board.update_items([via])
            return ok({"item_id": item_id, "updated": True},
                      message=f"Via {item_id} updated")
        except Exception as e:
            return error(f"edit_via failed: {e}", error_detail=str(e))

    # --- Board metadata ---
    elif operation == "set_board_title_block":
        try:
            from kipy.board import TitleBlockInfo
            tb = TitleBlockInfo()
            if text:
                tb.title = text
            if date_str:
                tb.date = date_str
            if rev:
                tb.revision = rev
            if company:
                tb.company = company
            board.set_title_block_info(tb)
            return ok({"title": text, "date": date_str, "rev": rev, "company": company},
                      message="Board title block updated")
        except Exception as e:
            return error(f"set_board_title_block failed: {e}", error_detail=str(e))

    elif operation == "set_board_origin":
        if x_mm is None or y_mm is None:
            return error("set_board_origin requires x_mm, y_mm")
        try:
            from kipy.common_types import Vector2
            from ..utils.units import mm_to_nm
            from kipy.board_commands_pb2 import BoardOriginType
            ot = BoardOriginType.BOT_GRID_ORIGIN if origin_type == "grid" else BoardOriginType.BOT_DRILL_PLACE_ORIGIN
            board.set_origin(ot, Vector2(x=mm_to_nm(x_mm), y=mm_to_nm(y_mm)))
            return ok({"origin_type": origin_type, "x_mm": x_mm, "y_mm": y_mm},
                      message=f"Board {origin_type} origin set to ({x_mm}, {y_mm})")
        except Exception as e:
            return error(f"set_board_origin failed: {e}", error_detail=str(e))

    elif operation == "set_enabled_layers":
        if not layers:
            return error("set_enabled_layers requires layers (list of layer names)")
        try:
            from kipy.board import BoardLayer
            from ..lookups import LAYER_NAME_TO_ID
            layer_ids = []
            for ln in layers:
                lid = LAYER_NAME_TO_ID.get(ln)
                if lid is not None:
                    layer_ids.append(lid)
                else:
                    return error(f"Unknown layer: {ln}")
            board.set_enabled_layers(layer_ids)
            return ok({"layers": layers, "count": len(layer_ids)},
                      message=f"Enabled {len(layer_ids)} layers")
        except Exception as e:
            return error(f"set_enabled_layers failed: {e}", error_detail=str(e))

    # --- Item locking ---
    elif operation == "lock_items":
        if not item_ids:
            return error("lock_items requires item_ids")
        try:
            from kipy.common_types import KIID
            modified = []
            for iid in item_ids:
                existing = board.get_items_by_id(KIID(iid))
                if existing:
                    item = existing[0]
                    item.locked = True
                    modified.append(item)
            if modified:
                board.update_items(modified)
            return ok({"locked_count": len(modified), "item_ids": item_ids},
                      message=f"Locked {len(modified)} item(s)")
        except Exception as e:
            return error(f"lock_items failed: {e}", error_detail=str(e))

    elif operation == "unlock_items":
        if not item_ids:
            return error("unlock_items requires item_ids")
        try:
            from kipy.common_types import KIID
            modified = []
            for iid in item_ids:
                existing = board.get_items_by_id(KIID(iid))
                if existing:
                    item = existing[0]
                    item.locked = False
                    modified.append(item)
            if modified:
                board.update_items(modified)
            return ok({"unlocked_count": len(modified), "item_ids": item_ids},
                      message=f"Unlocked {len(modified)} item(s)")
        except Exception as e:
            return error(f"unlock_items failed: {e}", error_detail=str(e))

    # --- Convenience: mounting hole ---
    elif operation == "add_mounting_hole":
        if x_mm is None or y_mm is None:
            return error("add_mounting_hole requires x_mm, y_mm")
        try:
            # Determine footprint lib_id based on drill size
            drill = size_mm or 3.2  # Default M3
            if drill <= 2.4:
                lib = "MountingHole:MountingHole_2.2mm_M2"
            elif drill <= 2.9:
                lib = "MountingHole:MountingHole_2.7mm_M2.5"
            elif drill <= 3.4:
                lib = "MountingHole:MountingHole_3.2mm_M3"
            elif drill <= 4.0:
                lib = "MountingHole:MountingHole_3.7mm_M3"
            elif drill <= 4.5:
                lib = "MountingHole:MountingHole_4.3mm_M4"
            else:
                lib = "MountingHole:MountingHole_5.0mm_M5"
            ref = reference or "H1"
            fp = make_footprint_instance(
                lib_id=lib, reference=ref, value="",
                x_mm=x_mm, y_mm=y_mm, rotation_deg=0.0, layer="F.Cu",
            )
            created = board.create_items(fp)
            return ok({"id": str(created[0].id) if created else None,
                        "lib_id": lib, "reference": ref,
                        "position": {"x_mm": x_mm, "y_mm": y_mm}},
                      message=f"Mounting hole {ref} ({lib}) placed at ({x_mm}, {y_mm})")
        except Exception as e:
            return error(f"add_mounting_hole failed: {e}", error_detail=str(e))

    # --- Board outline editing ---
    elif operation == "edit_board_outline":
        if not boundary:
            return error("edit_board_outline requires boundary (list of [x, y] coordinate pairs)")
        try:
            from ..serializers.board_items import make_board_shape_line
            created_items = []
            # Create line segments connecting consecutive boundary points
            pts = boundary + [boundary[0]]  # Close the polygon
            for i in range(len(pts) - 1):
                seg = make_board_shape_line(
                    start_x_mm=pts[i][0], start_y_mm=pts[i][1],
                    end_x_mm=pts[i + 1][0], end_y_mm=pts[i + 1][1],
                    layer="Edge.Cuts", line_width_mm=line_width_mm or 0.15,
                )
                created_items.append(seg)
            created = board.create_items(created_items)
            return ok({"created_count": len(created),
                        "segments": len(pts) - 1,
                        "layer": "Edge.Cuts"},
                      message=f"Board outline with {len(pts) - 1} segments added on Edge.Cuts")
        except Exception as e:
            return error(f"edit_board_outline failed: {e}", error_detail=str(e))

    # --- Interactive move (GUI) ---
    elif operation == "interactive_move":
        if not item_ids:
            return error("interactive_move requires item_ids")
        try:
            from kipy.common_types import KIID
            kiids = [KIID(iid) for iid in item_ids]
            board.interactive_move(kiids)
            return ok({"item_ids": item_ids},
                      message=f"Interactive move started for {len(item_ids)} item(s)")
        except Exception as e:
            return error(f"interactive_move failed: {e}", error_detail=str(e))

    # --- Query items by net ---
    elif operation == "get_items_by_net":
        if not net_name:
            return error("get_items_by_net requires net_name")
        try:
            from kipy.board import KiCadObjectType
            from ..serializers.board_items import _make_net
            items_list = board.get_items_by_net(_make_net(net_name))
            result = []
            for item in items_list[:limit]:
                result.append({"id": str(getattr(item, "id", "")),
                               "type": type(item).__name__})
            return ok({"net_name": net_name, "items": result, "count": len(result)})
        except Exception as e:
            return error(f"get_items_by_net failed: {e}", error_detail=str(e))

    # --- Additional queries ---
    elif operation == "get_items_by_netclass":
        try:
            from kipy.board import KiCadObjectType
            items_list = board.get_items_by_netclass(netclass_filter or "")
            result = [{"id": str(getattr(i, "id", "")), "type": type(i).__name__}
                      for i in items_list[:limit]]
            return ok({"netclass": netclass_filter, "items": result, "count": len(result)})
        except Exception as e:
            return error(f"get_items_by_netclass failed: {e}", error_detail=str(e))

    elif operation == "get_netclass_for_nets":
        try:
            from ..serializers.board_items import _make_net
            nets = [_make_net(net_name)] if net_name else list(board.get_nets())[:limit]
            netclass_map = board.get_netclass_for_nets(nets)
            result = {str(k): str(v) for k, v in netclass_map.items()}
            return ok({"netclass_assignments": result})
        except Exception as e:
            return error(f"get_netclass_for_nets failed: {e}", error_detail=str(e))

    elif operation == "get_groups":
        try:
            groups = list(board.get_groups())[:limit]
            result = [{"id": str(getattr(g, "id", "")), "name": getattr(g, "name", "")}
                      for g in groups]
            return ok({"groups": result, "count": len(result)})
        except Exception as e:
            return error(f"get_groups failed: {e}", error_detail=str(e))

    elif operation == "get_item_bounding_box":
        if not item_id:
            return error("get_item_bounding_box requires item_id")
        try:
            from kipy.common_types import KIID
            items = board.get_items_by_id(KIID(item_id))
            if not items:
                return error(f"Item {item_id} not found")
            bbox = board.get_item_bounding_box(items[0])
            return ok({"item_id": item_id, "bounding_box": str(bbox)})
        except Exception as e:
            return error(f"get_item_bounding_box failed: {e}", error_detail=str(e))

    elif operation == "get_visible_layers":
        try:
            vis = board.get_visible_layers()
            return ok({"visible_layers": [str(l) for l in vis]})
        except Exception as e:
            return error(f"get_visible_layers failed: {e}", error_detail=str(e))

    elif operation == "set_visible_layers":
        if not layers:
            return error("set_visible_layers requires layers")
        try:
            from ..lookups import LAYER_NAME_TO_ID
            layer_ids = [LAYER_NAME_TO_ID[ln] for ln in layers if ln in LAYER_NAME_TO_ID]
            board.set_visible_layers(layer_ids)
            return ok({"layers": layers, "count": len(layer_ids)}, message="Visible layers updated")
        except Exception as e:
            return error(f"set_visible_layers failed: {e}", error_detail=str(e))

    elif operation == "get_active_layer":
        try:
            active = board.get_active_layer()
            return ok({"active_layer": str(active)})
        except Exception as e:
            return error(f"get_active_layer failed: {e}", error_detail=str(e))

    elif operation == "set_active_layer":
        if not layer:
            return error("set_active_layer requires layer")
        try:
            from ..lookups import LAYER_NAME_TO_ID
            layer_id = LAYER_NAME_TO_ID.get(layer)
            if layer_id is None:
                return error(f"Unknown layer: {layer}")
            board.set_active_layer(layer_id)
            return ok({"active_layer": layer}, message=f"Active layer set to {layer}")
        except Exception as e:
            return error(f"set_active_layer failed: {e}", error_detail=str(e))

    elif operation == "remove_from_selection":
        if not item_ids:
            return error("remove_from_selection requires item_ids")
        try:
            from kipy.common_types import KIID
            kiids = [KIID(iid) for iid in item_ids]
            items = []
            for iid in kiids:
                items.extend(board.get_items_by_id(iid))
            board.remove_from_selection(items)
            return ok({"removed_count": len(items)}, message=f"Removed {len(items)} items from selection")
        except Exception as e:
            return error(f"remove_from_selection failed: {e}", error_detail=str(e))

    elif operation == "get_graphics_defaults":
        try:
            defaults = board.get_graphics_defaults()
            result = {str(k): str(v) for k, v in defaults.items()}
            return ok({"graphics_defaults": result})
        except Exception as e:
            return error(f"get_graphics_defaults failed: {e}", error_detail=str(e))

    elif operation == "get_layer_name":
        if not layer:
            return error("get_layer_name requires layer")
        try:
            from ..lookups import LAYER_NAME_TO_ID
            layer_id = LAYER_NAME_TO_ID.get(layer)
            if layer_id is None:
                return error(f"Unknown layer: {layer}")
            name = board.get_layer_name(layer_id)
            return ok({"layer": layer, "name": str(name)})
        except Exception as e:
            return error(f"get_layer_name failed: {e}", error_detail=str(e))

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
