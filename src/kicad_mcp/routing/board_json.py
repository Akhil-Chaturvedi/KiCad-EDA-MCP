"""Serialize KiCad IPC API board data to Freerouting JSON format.

This module converts board data obtained via the KiCad IPC API into the
JSON format expected by Freerouting's ``/jobs/{jobId}/input/json`` endpoint.

This avoids the DSN/SES conversion entirely — the board is serialized to
JSON directly from the live IPC API session and uploaded to Freerouting.

Adapted from the KiCad plugin's ``board_json_helpers.py``
(https://github.com/freerouting/freerouting, GPLv3), which uses SWIG
``pcbnew`` to walk the board.  This version uses the IPC API instead.

The Freerouting JSON schema::

    {
        "designName": "my_board",
        "unit": "MM",
        "resolution": 1.0,
        "layers": [{"index": 0, "name": "F.Cu", "type": "signal"}],
        "netClasses": [{"name": "Default", "clearance": 0.2, ...}],
        "nets": [{"id": 1, "name": "GND", "className": "Default"}],
        "clearanceRules": [{"classA": "...", "classB": "...", "clearance": 0.3}],
        "components": [{"reference": "R1", "pads": [...]}],
        "outline": {"corners": [...], "clearance": 0.5},
        "traces": [{"netName": "...", "width": 0.25, "points": [...]}],
        "vias": [{"netName": "...", "position": {...}, "diameter": 0.8}],
        "conductionAreas": [{"netName": "...", "polygon": [...]}]
    }
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Safely convert a value to float."""
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_str(val: Any) -> str:
    """Safely convert a value to string."""
    if val is None:
        return ""
    return str(val)


def serialize_board_to_freerouting_json(
    board_info: Dict[str, Any],
    footprints: List[Dict[str, Any]],
    pads: List[Dict[str, Any]],
    tracks: List[Dict[str, Any]],
    vias: List[Dict[str, Any]],
    zones: List[Dict[str, Any]],
    nets: List[Dict[str, Any]],
    net_classes: Optional[List[Dict[str, Any]]] = None,
    stackup: Optional[List[Dict[str, Any]]] = None,
    design_rules: Optional[Dict[str, Any]] = None,
    shapes: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Serialize IPC API board data to Freerouting JSON format.

    All data comes from the KiCad IPC API (``board.get_info()``,
    ``board.get_footprints()``, etc.).  The result is a JSON string
    that can be uploaded to Freerouting via ``upload_board_json()``.

    Args:
        board_info: Board summary from ``get_info()``.
        footprints: List of footprints from ``get_footprints()``.
        pads: List of pads from ``get_pads()``.
        tracks: List of tracks from ``get_tracks()``.
        vias: List of vias from ``get_vias()``.
        zones: List of zones from ``get_zones()``.
        nets: List of nets from ``get_nets()``.
        net_classes: Optional net classes from ``get_net_classes()``.
        stackup: Optional layer stackup from ``get_stackup()``.
        design_rules: Optional design rules from ``get_design_rules()``.
        shapes: Optional graphic shapes from ``get_shapes()`` (for outline).

    Returns:
        JSON string conforming to the Freerouting KiCadBoardJson schema.
    """
    data: Dict[str, Any] = {
        "designName": _safe_str(board_info.get("name", "Untitled")),
        "unit": "MM",
        "resolution": 1.0,
        "layers": [],
        "netClasses": [],
        "nets": [],
        "clearanceRules": [],
        "components": [],
        "outline": {"corners": [], "clearance": 0.5},
        "traces": [],
        "vias": [],
        "conductionAreas": [],
    }

    # Build copper layer index mapping.
    layer_id_to_index: Dict[int, int] = {}
    copper_layers: List[Dict[str, Any]] = []

    if stackup:
        idx = 0
        for layer in stackup:
            if _is_copper_layer(layer):
                layer_id = layer.get("id", idx)
                layer_id_to_index[layer_id] = idx
                copper_layers.append(layer)
                idx += 1
    else:
        # Default 2-layer board.
        layer_id_to_index = {0: 0, 31: 1}
        copper_layers = [
            {"id": 0, "name": "F.Cu"},
            {"id": 31, "name": "B.Cu"},
        ]

    _collect_layers(copper_layers, data)
    _collect_net_classes(net_classes, design_rules, data)
    _collect_nets(nets, data)
    _collect_clearance_rules(design_rules, data)
    _collect_components(footprints, pads, data)
    _collect_traces(tracks, layer_id_to_index, data)
    _collect_vias(vias, data)
    _collect_conduction_areas(zones, layer_id_to_index, data)
    _collect_outline(shapes, data)

    return json.dumps(data, indent=2)


def _is_copper_layer(layer: Dict[str, Any]) -> bool:
    """Check if a layer is a copper (signal) layer."""
    layer_type = _safe_str(layer.get("type", "")).lower()
    layer_name = _safe_str(layer.get("name", "")).lower()
    if "copper" in layer_type or "signal" in layer_type:
        return True
    # Common copper layer names.
    copper_names = {"f.cu", "b.cu", "in1.cu", "in2.cu", "in3.cu", "in4.cu"}
    return layer_name in copper_names or ".cu" in layer_name


def _collect_layers(
    copper_layers: List[Dict[str, Any]], data: Dict[str, Any]
) -> None:
    """Populate layers from copper layer list."""
    for idx, layer in enumerate(copper_layers):
        data["layers"].append(
            {
                "index": idx,
                "name": _safe_str(layer.get("name", f"Layer{idx}")),
                "type": "signal",
            }
        )


def _collect_net_classes(
    net_classes: Optional[List[Dict[str, Any]]],
    design_rules: Optional[Dict[str, Any]],
    data: Dict[str, Any],
) -> None:
    """Populate netClasses from IPC API data."""
    if not net_classes:
        # Use defaults from design rules or standard values.
        clearance = 0.2  # mm
        trace_width = 0.25  # mm
        if design_rules:
            clearance = _safe_float(
                design_rules.get("min_clearance", clearance)
            )
            trace_width = _safe_float(
                design_rules.get("min_track_width", trace_width)
            )
        data["netClasses"].append(
            {
                "name": "Default",
                "clearance": clearance,
                "traceWidth": trace_width,
                "viaDiameter": 0.6,
                "viaDrill": 0.3,
                "uviaDiameter": 0.3,
                "uviaDrill": 0.1,
            }
        )
        return

    for nc in net_classes:
        name = _safe_str(nc.get("name", "Default"))
        data["netClasses"].append(
            {
                "name": name,
                "clearance": _safe_float(nc.get("clearance", 0.2)),
                "traceWidth": _safe_float(nc.get("track_width", 0.25)),
                "viaDiameter": _safe_float(nc.get("via_diameter", 0.6)),
                "viaDrill": _safe_float(nc.get("via_drill", 0.3)),
                "uviaDiameter": _safe_float(nc.get("uvia_diameter", 0.3)),
                "uviaDrill": _safe_float(nc.get("uvia_drill", 0.1)),
            }
        )


def _collect_nets(
    nets: List[Dict[str, Any]], data: Dict[str, Any]
) -> None:
    """Populate nets from IPC API data."""
    for net in nets:
        net_id = net.get("id") or net.get("code") or 0
        if net_id <= 0:
            continue
        data["nets"].append(
            {
                "id": net_id,
                "name": _safe_str(net.get("name", f"Net-{net_id}")),
                "className": _safe_str(net.get("class_name") or net.get("netclass", "Default")),
                "containsPlane": False,
            }
        )


def _collect_clearance_rules(
    design_rules: Optional[Dict[str, Any]],
    data: Dict[str, Any],
) -> None:
    """Populate clearanceRules from design rules."""
    if not design_rules:
        return

    # Parse custom rules if available.
    custom_rules = design_rules.get("custom_rules")
    if custom_rules and isinstance(custom_rules, str):
        import re

        rule_pattern = re.compile(
            r'\(rule\s+"([^"]+)"\s*(.*?)\)', re.DOTALL
        )
        clearance_pattern = re.compile(
            r'\(constraint\s+clearance\s+\(min\s+([\d.]+)(mm|mil|in|um)\)\)'
        )
        condition_pattern = re.compile(
            r"A\.NetClass\s*==\s*'([^']+)'.*?B\.NetClass\s*==\s*'([^']+)'"
        )

        for match in rule_pattern.finditer(custom_rules):
            rule_body = match.group(2)
            cl_match = clearance_pattern.search(rule_body)
            if not cl_match:
                continue
            val = float(cl_match.group(1))
            unit = cl_match.group(2)
            if unit == "mil":
                val *= 0.0254
            elif unit == "in":
                val *= 25.4
            elif unit == "um":
                val /= 1000.0

            cond_match = condition_pattern.search(rule_body)
            if cond_match:
                data["clearanceRules"].append(
                    {
                        "classA": cond_match.group(1),
                        "classB": cond_match.group(2),
                        "clearance": val,
                    }
                )


def _collect_components(
    footprints: List[Dict[str, Any]],
    pads: List[Dict[str, Any]],
    data: Dict[str, Any],
) -> None:
    """Populate components and their pads from IPC API data."""
    # Group pads by reference.
    pads_by_ref: Dict[str, List[Dict[str, Any]]] = {}
    for pad in pads:
        ref = _safe_str(pad.get("reference") or pad.get("parent"))
        if ref:
            pads_by_ref.setdefault(ref, []).append(pad)

    for fp in footprints:
        ref = _safe_str(fp.get("reference", ""))
        pos = fp.get("position", {})
        fp_rot = _safe_float(fp.get("rotation", 0.0))

        # Compute rotation matrix for local pad coordinates.
        rot_rad = -math.radians(fp_rot)
        cos_rot = math.cos(rot_rad)
        sin_rot = math.sin(rot_rad)

        component: Dict[str, Any] = {
            "reference": ref,
            "value": _safe_str(fp.get("value", "")),
            "footprint": _safe_str(
                fp.get("lib_id") or fp.get("footprint") or fp.get("fpid", "")
            ),
            "position": {
                "x": _safe_float(pos.get("x", 0.0)),
                "y": _safe_float(pos.get("y", 0.0)),
            },
            "rotation": fp_rot,
            "layer": _safe_str(fp.get("layer", "F.Cu")),
            "pads": [],
        }

        # Add pads for this component.
        for pad in pads_by_ref.get(ref, []):
            pad_pos = pad.get("position", {})
            pad_size = pad.get("size", {})

            # Convert pad position to local coordinates.
            pad_x = _safe_float(pad_pos.get("x", 0.0))
            pad_y = _safe_float(pad_pos.get("y", 0.0))
            fp_x = component["position"]["x"]
            fp_y = component["position"]["y"]
            dx = pad_x - fp_x
            dy = pad_y - fp_y
            local_dx = dx * cos_rot - dy * sin_rot
            local_dy = dx * sin_rot + dy * cos_rot

            component["pads"].append(
                {
                    "name": _safe_str(pad.get("number") or pad.get("name", "")),
                    "netName": _safe_str(pad.get("net", "")),
                    "shape": _pad_shape_str(pad.get("shape", "rect")),
                    "size": {
                        "x": _safe_float(pad_size.get("x", 0.5)),
                        "y": _safe_float(pad_size.get("y", 0.5)),
                    },
                    "offset": {"x": local_dx, "y": local_dy},
                    "drill": _safe_float(pad.get("drill", 0.0)),
                    "layers": _pad_layers_list(pad),
                }
            )

        data["components"].append(component)


def _pad_shape_str(shape: Any) -> str:
    """Convert pad shape to Freerouting format."""
    s = _safe_str(shape).lower()
    if "circle" in s or "round" in s:
        return "circle"
    if "oval" in s:
        return "oval"
    return "rect"


def _pad_layers_list(pad: Dict[str, Any]) -> List[str]:
    """Get list of layer names for a pad."""
    layers = pad.get("layers")
    if isinstance(layers, list):
        return [_safe_str(l) for l in layers]
    if isinstance(layers, str):
        return [layers]
    # Default to the pad's layer or F.Cu.
    return [_safe_str(pad.get("layer", "F.Cu"))]


def _collect_traces(
    tracks: List[Dict[str, Any]],
    layer_id_to_index: Dict[int, int],
    data: Dict[str, Any],
) -> None:
    """Populate traces from IPC API track data."""
    trace_id = 1
    for track in tracks:
        # Skip arc tracks for now (Freerouting JSON doesn't support arcs).
        if track.get("type", "").lower() == "arc":
            continue

        start = track.get("start", {})
        end = track.get("end", {})
        points = [
            {"x": _safe_float(start.get("x", 0.0)), "y": _safe_float(start.get("y", 0.0))},
            {"x": _safe_float(end.get("x", 0.0)), "y": _safe_float(end.get("y", 0.0))},
        ]

        layer = track.get("layer", 0)
        layer_idx = layer_id_to_index.get(
            layer if isinstance(layer, int) else 0, 0
        )

        data["traces"].append(
            {
                "id": trace_id,
                "netName": _safe_str(track.get("net", "")),
                "width": _safe_float(track.get("width", 0.25)),
                "layerIndex": layer_idx,
                "points": points,
            }
        )
        trace_id += 1


def _collect_vias(
    vias: List[Dict[str, Any]], data: Dict[str, Any]
) -> None:
    """Populate vias from IPC API via data."""
    via_id = 1
    for via in vias:
        pos = via.get("position", via.get("start", {}))
        data["vias"].append(
            {
                "id": via_id,
                "netName": _safe_str(via.get("net", "")),
                "position": {
                    "x": _safe_float(pos.get("x", 0.0)),
                    "y": _safe_float(pos.get("y", 0.0)),
                },
                "diameter": _safe_float(via.get("size", via.get("width", 0.8))),
                "drill": _safe_float(via.get("drill", 0.4)),
                "startLayerIndex": 0,
                "endLayerIndex": 1,
            }
        )
        via_id += 1


def _collect_conduction_areas(
    zones: List[Dict[str, Any]],
    layer_id_to_index: Dict[int, int],
    data: Dict[str, Any],
) -> None:
    """Populate conductionAreas from IPC API zone data."""
    zone_id = 1
    for zone in zones:
        boundary = zone.get("boundary") or zone.get("polygon") or []
        if not boundary:
            continue

        points = []
        for pt in boundary:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                points.append({"x": _safe_float(pt[0]), "y": _safe_float(pt[1])})
            elif isinstance(pt, dict):
                points.append(
                    {"x": _safe_float(pt.get("x", 0.0)), "y": _safe_float(pt.get("y", 0.0))}
                )

        layer = zone.get("layer", 0)
        layer_idx = layer_id_to_index.get(
            layer if isinstance(layer, int) else 0, 0
        )

        data["conductionAreas"].append(
            {
                "id": zone_id,
                "netName": _safe_str(zone.get("net", "")),
                "layerIndex": layer_idx,
                "isObstacle": bool(zone.get("is_keepout", False)),
                "polygon": points,
            }
        )
        zone_id += 1


def _collect_outline(
    shapes: Optional[List[Dict[str, Any]]],
    data: Dict[str, Any],
) -> None:
    """Populate outline from Edge.Cuts shapes."""
    if not shapes:
        return

    corners = []
    for shape in shapes:
        # Only collect Edge.Cuts shapes.
        layer = _safe_str(shape.get("layer", "")).lower()
        if "edge" not in layer and "cuts" not in layer:
            continue

        shape_type = _safe_str(shape.get("type", "")).lower()

        if "rect" in shape_type or "polygon" in shape_type:
            # Rectangle or polygon — get all corners.
            pts = shape.get("points") or shape.get("corners") or []
            for pt in pts:
                if isinstance(pt, dict):
                    corners.append(
                        {"x": _safe_float(pt.get("x", 0.0)), "y": _safe_float(pt.get("y", 0.0))}
                    )
                elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    corners.append({"x": _safe_float(pt[0]), "y": _safe_float(pt[1])})
        elif "line" in shape_type or shape_type == "":
            # Line segment — add start and end.
            start = shape.get("start", {})
            end = shape.get("end", {})
            if start:
                corners.append(
                    {"x": _safe_float(start.get("x", 0.0)), "y": _safe_float(start.get("y", 0.0))}
                )
            if end:
                corners.append(
                    {"x": _safe_float(end.get("x", 0.0)), "y": _safe_float(end.get("y", 0.0))}
                )

    if corners:
        data["outline"]["corners"] = corners


def apply_routing_result_json(
    result_json: Union[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Parse Freerouting JSON routing result into IPC API item descriptors.

    This converts the Freerouting JSON output (traces + vias) into
    ``create_items()`` descriptors that can be applied to the live board
    via the IPC API.

    Args:
        result_json: Routing result as JSON string or parsed dict.

    Returns:
        List of item descriptors for ``board.create_items()``.
    """
    if isinstance(result_json, str):
        data = json.loads(result_json)
    else:
        data = result_json

    items: List[Dict[str, Any]] = []

    # Build net name → layer index mapping.
    layer_names = data.get("layers", [])
    layer_index_to_name = {
        l.get("index", i): _safe_str(l.get("name"))
        for i, l in enumerate(layer_names)
    }

    # Traces.
    for trace in data.get("traces", []):
        net_name = _safe_str(trace.get("netName", ""))
        width = _safe_float(trace.get("width", 0.25))
        layer_idx = trace.get("layerIndex", 0)
        layer_name = layer_index_to_name.get(layer_idx, "F.Cu")
        points = trace.get("points", [])

        for i in range(len(points) - 1):
            items.append(
                {
                    "type": "track",
                    "start": [points[i]["x"], points[i]["y"]],
                    "end": [points[i + 1]["x"], points[i + 1]["y"]],
                    "width": width,
                    "layer": layer_name,
                    "net": net_name,
                }
            )

    # Vias.
    for via in data.get("vias", []):
        net_name = _safe_str(via.get("netName", ""))
        pos = via.get("position", {})
        items.append(
            {
                "type": "via",
                "position": [pos.get("x", 0.0), pos.get("y", 0.0)],
                "size": _safe_float(via.get("diameter", 0.8)),
                "drill": _safe_float(via.get("drill", 0.4)),
                "net": net_name,
            }
        )

    return items
