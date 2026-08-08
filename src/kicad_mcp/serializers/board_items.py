"""
Board item serialization helpers — convert simple JSON descriptions into kipy
IPC objects for use with board.create_items() and board.update_items().

These helpers bridge the gap between the MCP server's JSON-based API and
kipy's protobuf-based IPC objects.

All physical dimensions are in millimeters (converted to nanometers internally).
"""

from __future__ import annotations

import logging
from typing import Any

from ..utils.units import mm_to_nm

logger = logging.getLogger(__name__)


def _make_vector2(x_mm: float, y_mm: float) -> Any:
    """Create a kipy Vector2 from mm coordinates.

    kipy's ``Vector2`` constructor signature changed across versions:
      * newer kipy (KiCad 10+): ``Vector2(proto=None)`` — use the
        ``Vector2.from_xy_mm(x, y)`` classmethod.
      * older kipy: ``Vector2(x, y)`` accepted positional args.

    This helper tries the modern classmethod first and falls back to the
    legacy constructor so item creation works on both (BUG: previously only
    the legacy call was used, which raised ``TypeError`` on modern kipy).
    """
    from kipy.geometry import Vector2

    from_xy_mm = getattr(Vector2, "from_xy_mm", None)
    if callable(from_xy_mm):
        return from_xy_mm(x_mm, y_mm)
    return Vector2(x_mm, y_mm)  # legacy kipy fallback


def _enum(enum_cls: Any, *candidate_names: str, default: Any = None) -> Any:
    """Resolve a protobuf enum value by trying several alias names.

    kipy renamed many enum values across versions (e.g. ``VIAT_THROUGH`` →
    ``VT_THROUGH``, ``ZT_FILL`` → ``ZT_COPPER``). This helper returns the first
    candidate that exists on ``enum_cls`` so the serializer works across kipy
    versions. Falls back to ``default`` (or the enum's first value) if none match.
    """
    keys = set(getattr(enum_cls, "keys", lambda: [])())
    for name in candidate_names:
        if name in keys:
            return enum_cls.values()[list(keys).index(name)]
    if default is not None:
        return default
    vals = list(enum_cls.values())
    return vals[0] if vals else 0


def _make_net(net_name: str) -> Any:
    """Create a kipy Net object by name."""
    from kipy.board_types import Net
    return Net(name=net_name)


def _make_board_layer(layer_name: str) -> int:
    """Convert a layer name string to a kipy BoardLayer enum value."""
    from kipy.board_types import BoardLayer
    layer_map = {
        "F.Cu": BoardLayer.BL_F_Cu,
        "B.Cu": BoardLayer.BL_B_Cu,
        "In1.Cu": BoardLayer.BL_In1_Cu,
        "In2.Cu": BoardLayer.BL_In2_Cu,
        "In3.Cu": BoardLayer.BL_In3_Cu,
        "In4.Cu": BoardLayer.BL_In4_Cu,
        "In5.Cu": BoardLayer.BL_In5_Cu,
        "In6.Cu": BoardLayer.BL_In6_Cu,
        "In7.Cu": BoardLayer.BL_In7_Cu,
        "In8.Cu": BoardLayer.BL_In8_Cu,
        "In9.Cu": BoardLayer.BL_In9_Cu,
        "In10.Cu": BoardLayer.BL_In10_Cu,
        "In11.Cu": BoardLayer.BL_In11_Cu,
        "In12.Cu": BoardLayer.BL_In12_Cu,
        "In13.Cu": BoardLayer.BL_In13_Cu,
        "In14.Cu": BoardLayer.BL_In14_Cu,
        "In15.Cu": BoardLayer.BL_In15_Cu,
        "F.SilkS": BoardLayer.BL_F_SilkS,
        "B.SilkS": BoardLayer.BL_B_SilkS,
        "F.Mask": BoardLayer.BL_F_Mask,
        "B.Mask": BoardLayer.BL_B_Mask,
        "F.Paste": BoardLayer.BL_F_Paste,
        "B.Paste": BoardLayer.BL_B_Paste,
        "Edge.Cuts": BoardLayer.BL_Edge_Cuts,
        "F.CrtYd": BoardLayer.BL_F_CrtYd,
        "B.CrtYd": BoardLayer.BL_B_CrtYd,
        "F.Fab": BoardLayer.BL_F_Fab,
        "B.Fab": BoardLayer.BL_B_Fab,
        "User.1": BoardLayer.BL_User_1,
        "User.2": BoardLayer.BL_User_2,
        "User.3": BoardLayer.BL_User_3,
        "User.4": BoardLayer.BL_User_4,
        "User.5": BoardLayer.BL_User_5,
        "User.6": BoardLayer.BL_User_6,
        "User.7": BoardLayer.BL_User_7,
        "User.8": BoardLayer.BL_User_8,
        "User.9": BoardLayer.BL_User_9,
    }
    if layer_name in layer_map:
        return layer_map[layer_name]
    # Try to parse as a numeric layer ID
    try:
        return int(layer_name)
    except (ValueError, TypeError):
        logger.warning("Unknown layer name %r, defaulting to F.Cu", layer_name)
        return BoardLayer.BL_F_Cu


def make_track(
    start_x_mm: float,
    start_y_mm: float,
    end_x_mm: float,
    end_y_mm: float,
    width_mm: float = 0.25,
    layer: str = "F.Cu",
    net_name: str = "",
) -> Any:
    """
    Create a kipy Track object.

    Args:
        start_x_mm: Start X coordinate in mm.
        start_y_mm: Start Y coordinate in mm.
        end_x_mm: End X coordinate in mm.
        end_y_mm: End Y coordinate in mm.
        width_mm: Track width in mm (default 0.25).
        layer: Layer name (e.g. "F.Cu", "B.Cu").
        net_name: Net name to assign (empty string = no net).

    Returns:
        A kipy Track Wrapper ready for board.create_items().
    """
    from kipy.board_types import Track

    track = Track()
    track.start = _make_vector2(start_x_mm, start_y_mm)
    track.end = _make_vector2(end_x_mm, end_y_mm)
    track.width = mm_to_nm(width_mm)
    track.layer = _make_board_layer(layer)
    if net_name:
        track.net = _make_net(net_name)
    return track


def make_via(
    x_mm: float,
    y_mm: float,
    drill_mm: float = 0.3,
    size_mm: float = 0.6,
    net_name: str = "",
    via_type: str = "through",
) -> Any:
    """
    Create a kipy Via object.

    Args:
        x_mm: X coordinate in mm.
        y_mm: Y coordinate in mm.
        drill_mm: Drill diameter in mm (default 0.3).
        size_mm: Pad diameter in mm (default 0.6).
        net_name: Net name to assign (empty string = no net).
        via_type: "through", "blind_buried", or "microvia".

    Returns:
        A kipy Via Wrapper ready for board.create_items().
    """
    from kipy.board_types import Via, ViaType, DrillProperties, PadStack

    via = Via()
    via.position = _make_vector2(x_mm, y_mm)

    # Set via type. Enum names differ across kipy versions (VIAT_* vs VT_*),
    # and the attribute is ``type`` on modern kipy (legacy: ``via_type``).
    vt = via_type.lower()
    if vt == "microvia":
        vtype = _enum(ViaType, "VT_MICRO", "VIAT_MICROVIA")
    elif vt == "blind_buried":
        vtype = _enum(ViaType, "VT_BLIND_BURIED", "VIAT_BLIND_BURIED")
    else:
        vtype = _enum(ViaType, "VT_THROUGH", "VIAT_THROUGH")
    setattr(via, "type", vtype)  # modern kipy; harmless on legacy

    # Set drill + pad diameter. Modern kipy exposes convenience attributes
    # (``drill_diameter`` / ``diameter``) directly on Via; legacy needed
    # DrillProperties + padstack.copper_layers[].size. Support both.
    try:
        via.drill_diameter = mm_to_nm(drill_mm)
        via.diameter = mm_to_nm(size_mm)
    except AttributeError:
        drill = DrillProperties()
        drill.diameter = _make_vector2(drill_mm, drill_mm)
        drill.shape = 0  # 0 = circular
        via.padstack.drill = drill
        if via.padstack.copper_layers:
            via.padstack.copper_layers[0].size = _make_vector2(size_mm, size_mm)

    if net_name:
        via.net = _make_net(net_name)

    return via


def make_footprint_instance(
    lib_id: str,
    reference: str,
    value: str = "",
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    rotation_deg: float = 0.0,
    layer: str = "F.Cu",
) -> Any:
    """
    Create a kipy FootprintInstance object.

    NOTE: This creates a footprint instance from a library identifier.
    The footprint must exist in KiCad's configured library paths.

    Args:
        lib_id: Library identifier (e.g. "Resistor_SMD:R_0805_2012Metric").
        reference: Reference designator (e.g. "R1").
        value: Component value (e.g. "10k").
        x_mm: X position in mm.
        y_mm: Y position in mm.
        rotation_deg: Rotation in degrees.
        layer: Layer to place on ("F.Cu" or "B.Cu").

    Returns:
        A kipy FootprintInstance Wrapper ready for board.create_items().
    """
    from kipy.board_types import (
        FootprintInstance,
        Footprint,
        LibraryIdentifier,
        Field,
        BoardText,
    )

    # Create the footprint definition with library reference.
    # LibraryIdentifier takes separate library/name fields, not a single string.
    fp_def = Footprint()
    lib_id_obj = LibraryIdentifier()
    if ":" in lib_id:
        lib_id_obj.library, lib_id_obj.name = lib_id.split(":", 1)
    else:
        lib_id_obj.library = ""
        lib_id_obj.name = lib_id
    fp_def.id = lib_id_obj

    # Create the instance. Several attributes are read-only on modern kipy;
    # set them best-effort. (For reliable placement prefer the dedicated
    # place_footprint operation, which uses kipy's high-level API.)
    fp = FootprintInstance()
    for attr, val in (
        ("definition", fp_def),
        ("position", _make_vector2(x_mm, y_mm)),
        ("layer", _make_board_layer(layer)),
        ("orientation", rotation_deg),
    ):
        try:
            setattr(fp, attr, val)
        except AttributeError:
            pass

    # Set reference/value fields best-effort
    try:
        ref_text = BoardText()
        ref_text.value = reference
        ref_field = Field()
        ref_field.text = ref_text
        fp.reference_field = ref_field
    except AttributeError:
        pass

    if value:
        try:
            val_text = BoardText()
            val_text.value = value
            val_field = Field()
            val_field.text = val_text
            fp.value_field = val_field
        except AttributeError:
            pass

    return fp


def make_zone(
    boundary_points: list[list[float]],
    layer: str = "F.Cu",
    net_name: str = "",
    clearance_mm: float = 0.0,
    fill_mode: str = "solid",
) -> Any:
    """
    Create a kipy Zone object.

    Args:
        boundary_points: List of [x, y] coordinate pairs defining the zone outline (mm).
        layer: Layer name (e.g. "F.Cu", "B.Cu", "GND").
        net_name: Net name to assign.
        clearance_mm: Clearance from other copper in mm.
        fill_mode: "solid", "hatched", or "none".

    Returns:
        A kipy Zone Wrapper ready for board.create_items().
    """
    from kipy.board_types import Zone, ZoneType, ZoneFillMode, ZoneBorderStyle
    from kipy.geometry import PolygonWithHoles

    zone = Zone()
    zone.layer = _make_board_layer(layer)

    # Zone type: attribute is ``type`` on modern kipy (legacy: ``zone_type``);
    # ZT_FILL was renamed to ZT_COPPER.
    ztype = _enum(ZoneType, "ZT_COPPER", "ZT_FILL")
    for attr in ("type", "zone_type"):
        try:
            setattr(zone, attr, ztype)
            break
        except AttributeError:
            continue

    if net_name:
        zone.net = _make_net(net_name)

    # Fill mode is read-only on modern kipy (set via refill after creation).
    # Set it best-effort for older kipy versions.
    fm = fill_mode.lower()
    if fm == "hatched":
        fmode = _enum(ZoneFillMode, "ZFM_HATCHED")
    elif fm == "none":
        fmode = _enum(ZoneFillMode, "ZFM_HATCHED", "ZFM_NONE")
    else:
        fmode = _enum(ZoneFillMode, "ZFM_SOLID")
    try:
        zone.fill_mode = fmode
    except AttributeError:
        pass

    # Border style (ZBS_POLYGON does not exist in newer kipy; use SOLID)
    try:
        zone.border_style = _enum(ZoneBorderStyle, "ZBS_SOLID", "ZBS_POLYGON")
    except AttributeError:
        pass

    # Build boundary polygon. Modern kipy uses ``outline`` (legacy: ``boundary``).
    poly = PolygonWithHoles()
    poly.vertices = [_make_vector2(x, y) for x, y in boundary_points]
    for attr in ("outline", "boundary"):
        try:
            setattr(zone, attr, poly)
            break
        except AttributeError:
            continue

    if clearance_mm > 0:
        try:
            zone.clearance = mm_to_nm(clearance_mm)
        except AttributeError:
            pass

    return zone


def make_board_text(
    text: str,
    x_mm: float,
    y_mm: float,
    layer: str = "F.SilkS",
    size_mm: float = 1.0,
    rotation_deg: float = 0.0,
) -> Any:
    """
    Create a kipy BoardText object.

    Args:
        text: The text string.
        x_mm: X position in mm.
        y_mm: Y position in mm.
        layer: Layer name (e.g. "F.SilkS", "B.SilkS", "F.Cu").
        size_mm: Text height in mm.
        rotation_deg: Rotation in degrees.

    Returns:
        A kipy BoardText Wrapper ready for board.create_items().
    """
    from kipy.board_types import BoardText, TextAttributes

    bt = BoardText()
    bt.value = text
    bt.position = _make_vector2(x_mm, y_mm)
    bt.layer = _make_board_layer(layer)

    # Set text attributes (size, rotation, etc.)
    attrs = TextAttributes()
    attrs.size = _make_vector2(size_mm, size_mm)
    attrs.rotation = rotation_deg
    bt.attributes = attrs

    return bt


def make_board_shape_line(
    start_x_mm: float,
    start_y_mm: float,
    end_x_mm: float,
    end_y_mm: float,
    layer: str = "F.SilkS",
    line_width_mm: float = 0.12,
) -> Any:
    """
    Create a kipy BoardSegment (graphic line) object.

    Args:
        start_x_mm: Start X coordinate in mm.
        start_y_mm: Start Y coordinate in mm.
        end_x_mm: End X coordinate in mm.
        end_y_mm: End Y coordinate in mm.
        layer: Layer name.
        line_width_mm: Line width in mm.

    Returns:
        A kipy BoardSegment Wrapper ready for board.create_items().
    """
    from kipy.board_types import BoardSegment, GraphicAttributes

    seg = BoardSegment()
    seg.start = _make_vector2(start_x_mm, start_y_mm)
    seg.end = _make_vector2(end_x_mm, end_y_mm)
    seg.layer = _make_board_layer(layer)

    attrs = GraphicAttributes()
    attrs.stroke_width = mm_to_nm(line_width_mm)
    seg.attributes = attrs

    return seg


def make_board_shape_circle(
    center_x_mm: float,
    center_y_mm: float,
    radius_mm: float,
    layer: str = "F.SilkS",
    line_width_mm: float = 0.12,
) -> Any:
    """
    Create a kipy BoardCircle (graphic circle) object.

    Args:
        center_x_mm: Center X coordinate in mm.
        center_y_mm: Center Y coordinate in mm.
        radius_mm: Radius in mm.
        layer: Layer name.
        line_width_mm: Line width in mm.

    Returns:
        A kipy BoardCircle Wrapper ready for board.create_items().
    """
    from kipy.board_types import BoardCircle, GraphicAttributes

    circ = BoardCircle()
    circ.center = _make_vector2(center_x_mm, center_y_mm)
    # The radius_point defines a point on the circle's circumference
    circ.radius_point = _make_vector2(center_x_mm + radius_mm, center_y_mm)
    circ.layer = _make_board_layer(layer)

    attrs = GraphicAttributes()
    attrs.stroke_width = mm_to_nm(line_width_mm)
    circ.attributes = attrs

    return circ


def make_board_shape_rect(
    top_left_x_mm: float,
    top_left_y_mm: float,
    bottom_right_x_mm: float,
    bottom_right_y_mm: float,
    layer: str = "F.SilkS",
    line_width_mm: float = 0.12,
) -> Any:
    """
    Create a kipy BoardRectangle (graphic rectangle) object.

    Args:
        top_left_x_mm: Top-left X coordinate in mm.
        top_left_y_mm: Top-left Y coordinate in mm.
        bottom_right_x_mm: Bottom-right X coordinate in mm.
        bottom_right_y_mm: Bottom-right Y coordinate in mm.
        layer: Layer name.
        line_width_mm: Line width in mm.

    Returns:
        A kipy BoardRectangle Wrapper ready for board.create_items().
    """
    from kipy.board_types import BoardRectangle, GraphicAttributes

    rect = BoardRectangle()
    rect.top_left = _make_vector2(top_left_x_mm, top_left_y_mm)
    rect.bottom_right = _make_vector2(bottom_right_x_mm, bottom_right_y_mm)
    rect.layer = _make_board_layer(layer)

    attrs = GraphicAttributes()
    attrs.stroke_width = mm_to_nm(line_width_mm)
    rect.attributes = attrs

    return rect


# ---------------------------------------------------------------------------
# Descriptor for the MCP tool — tells the LLM what JSON format to use
# ---------------------------------------------------------------------------

ITEM_CREATION_HELP = """
Create board items by passing a JSON array of item descriptors.

Each item descriptor is a dict with a "type" field and type-specific fields:

## Track (copper trace)
```json
{"type": "track", "start_x_mm": 10, "start_y_mm": 20, "end_x_mm": 30, "end_y_mm": 20, "width_mm": 0.25, "layer": "F.Cu", "net_name": "GND"}
```

## Via
```json
{"type": "via", "x_mm": 10, "y_mm": 20, "drill_mm": 0.3, "size_mm": 0.6, "net_name": "GND", "via_type": "through"}
```

## Footprint (place from library)
```json
{"type": "footprint", "lib_id": "Resistor_SMD:R_0805_2012Metric", "reference": "R1", "value": "10k", "x_mm": 50, "y_mm": 50, "rotation_deg": 0, "layer": "F.Cu"}
```

## Zone (copper fill)
```json
{"type": "zone", "boundary": [[10,10], [20,10], [20,20], [10,20]], "layer": "F.Cu", "net_name": "GND", "fill_mode": "solid"}
```

## Board Text
```json
{"type": "text", "text": "REV 1.0", "x_mm": 10, "y_mm": 10, "layer": "F.SilkS", "size_mm": 1.0, "rotation_deg": 0}
```

## Graphic Line
```json
{"type": "line", "start_x_mm": 0, "start_y_mm": 0, "end_x_mm": 10, "end_y_mm": 0, "layer": "F.SilkS", "line_width_mm": 0.12}
```

## Graphic Circle
```json
{"type": "circle", "center_x_mm": 5, "center_y_mm": 5, "radius_mm": 3, "layer": "F.SilkS", "line_width_mm": 0.12}
```

## Graphic Rectangle
```json
{"type": "rect", "top_left_x_mm": 0, "top_left_y_mm": 0, "bottom_right_x_mm": 10, "bottom_right_y_mm": 10, "layer": "F.SilkS", "line_width_mm": 0.12}
```
"""


def parse_item_descriptors(descriptors: list[dict[str, Any]]) -> list[Any]:
    """
    Parse a list of item descriptor dicts into kipy Wrapper objects.

    Each descriptor must have a "type" field. Returns a list of kipy objects
    ready for board.create_items().

    Args:
        descriptors: List of item descriptor dicts.

    Returns:
        List of kipy Wrapper objects.

    Raises:
        ValueError: If a descriptor has an unknown type or missing required fields.
    """
    items: list[Any] = []
    for desc in descriptors:
        item_type = desc.get("type", "").lower()
        if item_type == "track":
            items.append(make_track(
                start_x_mm=desc["start_x_mm"],
                start_y_mm=desc["start_y_mm"],
                end_x_mm=desc["end_x_mm"],
                end_y_mm=desc["end_y_mm"],
                width_mm=desc.get("width_mm", 0.25),
                layer=desc.get("layer", "F.Cu"),
                net_name=desc.get("net_name", ""),
            ))
        elif item_type == "via":
            items.append(make_via(
                x_mm=desc["x_mm"],
                y_mm=desc["y_mm"],
                drill_mm=desc.get("drill_mm", 0.3),
                size_mm=desc.get("size_mm", 0.6),
                net_name=desc.get("net_name", ""),
                via_type=desc.get("via_type", "through"),
            ))
        elif item_type == "footprint":
            items.append(make_footprint_instance(
                lib_id=desc["lib_id"],
                reference=desc["reference"],
                value=desc.get("value", ""),
                x_mm=desc.get("x_mm", 0.0),
                y_mm=desc.get("y_mm", 0.0),
                rotation_deg=desc.get("rotation_deg", 0.0),
                layer=desc.get("layer", "F.Cu"),
            ))
        elif item_type == "zone":
            items.append(make_zone(
                boundary_points=desc["boundary"],
                layer=desc.get("layer", "F.Cu"),
                net_name=desc.get("net_name", ""),
                clearance_mm=desc.get("clearance_mm", 0.0),
                fill_mode=desc.get("fill_mode", "solid"),
            ))
        elif item_type == "text":
            items.append(make_board_text(
                text=desc["text"],
                x_mm=desc["x_mm"],
                y_mm=desc["y_mm"],
                layer=desc.get("layer", "F.SilkS"),
                size_mm=desc.get("size_mm", 1.0),
                rotation_deg=desc.get("rotation_deg", 0.0),
            ))
        elif item_type == "line":
            items.append(make_board_shape_line(
                start_x_mm=desc["start_x_mm"],
                start_y_mm=desc["start_y_mm"],
                end_x_mm=desc["end_x_mm"],
                end_y_mm=desc["end_y_mm"],
                layer=desc.get("layer", "F.SilkS"),
                line_width_mm=desc.get("line_width_mm", 0.12),
            ))
        elif item_type == "circle":
            items.append(make_board_shape_circle(
                center_x_mm=desc["center_x_mm"],
                center_y_mm=desc["center_y_mm"],
                radius_mm=desc["radius_mm"],
                layer=desc.get("layer", "F.SilkS"),
                line_width_mm=desc.get("line_width_mm", 0.12),
            ))
        elif item_type == "rect":
            items.append(make_board_shape_rect(
                top_left_x_mm=desc["top_left_x_mm"],
                top_left_y_mm=desc["top_left_y_mm"],
                bottom_right_x_mm=desc["bottom_right_x_mm"],
                bottom_right_y_mm=desc["bottom_right_y_mm"],
                layer=desc.get("layer", "F.SilkS"),
                line_width_mm=desc.get("line_width_mm", 0.12),
            ))
        else:
            raise ValueError(f"Unknown item type: {item_type!r}. "
                             f"Valid types: track, via, footprint, zone, text, line, circle, rect")
    return items
