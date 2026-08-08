"""
Serializers — convert kipy (IPC API) objects to plain dicts for JSON responses.

Centralizes the IPC→dict conversion so all tools produce consistent output.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def serialize_vector2(vec: Any) -> dict[str, float]:
    """Serialize a kipy Vector2 to {x, y} in mm."""
    try:
        from ..utils.units import nm_to_mm

        return {"x_mm": round(nm_to_mm(vec.x), 4), "y_mm": round(nm_to_mm(vec.y), 4)}
    except Exception:
        return {"x": getattr(vec, "x", 0), "y": getattr(vec, "y", 0)}


def serialize_kiid(kiid: Any) -> str:
    """Serialize a KIID to string."""
    return str(kiid)


def serialize_footprint(fp: Any) -> dict[str, Any]:
    """Serialize a FootprintInstance to a dict."""
    try:
        result: dict[str, Any] = {
            "id": str(fp.id),
            "reference": fp.reference_field.text.value if hasattr(fp, "reference_field") else "",
            "value": fp.value_field.text.value if hasattr(fp, "value_field") else "",
            "position": serialize_vector2(fp.position),
            "layer": getattr(fp, "layer", 0),
            "orientation_deg": float(fp.orientation.degrees) if hasattr(fp, "orientation") else 0,
            "locked": getattr(fp, "locked", False),
        }
        # Add attributes if available
        if hasattr(fp, "attributes"):
            attrs = fp.attributes
            result["attributes"] = {
                "dnp": getattr(attrs, "do_not_populate", False),
                "exclude_from_bom": getattr(attrs, "exclude_from_bill_of_materials", False),
                "exclude_from_pos": getattr(attrs, "exclude_from_position_files", False),
            }
        return result
    except Exception as e:
        logger.debug("Error serializing footprint: %s", e)
        return {"id": str(getattr(fp, "id", "?")), "error": str(e)}


def serialize_pad(pad: Any) -> dict[str, Any]:
    """Serialize a Pad to a dict."""
    try:
        return {
            "id": str(pad.id),
            "number": getattr(pad, "number", ""),
            "position": serialize_vector2(pad.position),
            "net": getattr(pad.net, "name", "") if hasattr(pad, "net") else "",
            "pad_type": getattr(pad, "pad_type", 0),
        }
    except Exception as e:
        return {"id": str(getattr(pad, "id", "?")), "error": str(e)}


def serialize_track(track: Any) -> dict[str, Any]:
    """Serialize a Track to a dict."""
    try:
        from ..utils.units import nm_to_mm

        return {
            "id": str(getattr(track, "id", "")),
            "start": serialize_vector2(track.start),
            "end": serialize_vector2(track.end),
            "layer": getattr(track, "layer", 0),
            "width_mm": round(nm_to_mm(getattr(track, "width", 0)), 4),
            "net": getattr(track.net, "name", "") if hasattr(track, "net") else "",
            "length_mm": round(nm_to_mm(track.length()), 4) if hasattr(track, "length") else None,
        }
    except Exception as e:
        return {"error": str(e)}


def serialize_via(via: Any) -> dict[str, Any]:
    """Serialize a Via to a dict."""
    try:
        return {
            "id": str(getattr(via, "id", "")),
            "position": serialize_vector2(via.position),
            "net": getattr(via.net, "name", "") if hasattr(via, "net") else "",
            "drill": serialize_vector2(via.padstack.drill.diameter) if hasattr(via, "padstack") else None,
        }
    except Exception as e:
        return {"error": str(e)}


def serialize_zone(zone: Any) -> dict[str, Any]:
    """Serialize a Zone to a dict."""
    try:
        return {
            "id": str(getattr(zone, "id", "")),
            "layer": getattr(zone, "layer", 0),
            "net": getattr(zone.net, "name", "") if hasattr(zone, "net") else "",
        }
    except Exception as e:
        return {"error": str(e)}


def serialize_net(net: Any) -> dict[str, Any]:
    """Serialize a Net to a dict."""
    try:
        return {
            "name": getattr(net, "name", ""),
        }
    except Exception as e:
        return {"error": str(e)}


def serialize_stackup(stackup: Any) -> dict[str, Any]:
    """Serialize a BoardStackup to a dict."""
    try:
        layers = []
        for layer in getattr(stackup, "layers", []):
            layers.append({
                "layer": getattr(layer, "layer", 0),
                "name": getattr(layer, "user_name", ""),
                "thickness_um": getattr(layer, "thickness", 0) // 1000,
                "type": getattr(layer, "type", 0),
                "enabled": getattr(layer, "enabled", True),
            })
        return {"layers": layers}
    except Exception as e:
        return {"error": str(e)}


def serialize_title_block(tb: Any) -> dict[str, Any]:
    """Serialize a TitleBlockInfo to a dict."""
    try:
        return {
            "title": getattr(tb, "title", ""),
            "date": getattr(tb, "date", ""),
            "revision": getattr(tb, "revision", ""),
            "company": getattr(tb, "company", ""),
        }
    except Exception as e:
        return {"error": str(e)}
