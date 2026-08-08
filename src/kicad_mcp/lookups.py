"""
Lookup tables for KiCad layers, enums, and human-readable name mappings.

Centralizes the int <-> name conversions so tools can accept both
human-readable names ("F.Cu") and numeric IDs.
"""

from __future__ import annotations

from typing import Iterable

# ---------------------------------------------------------------------------
# Board layers — canonical names mapped to numeric IDs.
# These follow the KiCad BoardLayer enum from the IPC API (kipy.board.BoardLayer).
# ---------------------------------------------------------------------------

#: Canonical layer name -> numeric ID
LAYER_NAME_TO_ID: dict[str, int] = {
    # Copper layers
    "F.Cu": 0,
    "In1.Cu": 1,
    "In2.Cu": 2,
    "In3.Cu": 3,
    "In4.Cu": 4,
    "In5.Cu": 5,
    "In6.Cu": 6,
    "In7.Cu": 7,
    "In8.Cu": 8,
    "In9.Cu": 9,
    "In10.Cu": 10,
    "In11.Cu": 11,
    "In12.Cu": 12,
    "In13.Cu": 13,
    "In14.Cu": 14,
    "In15.Cu": 15,
    "In16.Cu": 16,
    "In17.Cu": 17,
    "In18.Cu": 18,
    "In19.Cu": 19,
    "In20.Cu": 20,
    "In21.Cu": 21,
    "In22.Cu": 22,
    "In23.Cu": 23,
    "In24.Cu": 24,
    "In25.Cu": 25,
    "In26.Cu": 26,
    "In27.Cu": 27,
    "In28.Cu": 28,
    "In29.Cu": 29,
    "In30.Cu": 30,
    "B.Cu": 31,
    # Technical layers
    "B.Adhes": 32,
    "F.Adhes": 33,
    "B.Paste": 34,
    "F.Paste": 35,
    "B.SilkS": 36,
    "F.SilkS": 37,
    "B.Mask": 38,
    "F.Mask": 39,
    "Dwgs.User": 40,
    "Cmts.User": 41,
    "Eco1.User": 42,
    "Eco2.User": 43,
    "Edge.Cuts": 44,
    "Margin": 45,
    "B.CrtYd": 46,
    "F.CrtYd": 47,
    "B.Fab": 48,
    "F.Fab": 49,
    # User layers
    "User.1": 50,
    "User.2": 51,
    "User.3": 52,
    "User.4": 53,
    "User.5": 54,
    "User.6": 55,
    "User.7": 56,
    "User.8": 57,
    "User.9": 58,
}

#: Numeric ID -> canonical layer name (reverse mapping)
LAYER_ID_TO_NAME: dict[int, str] = {v: k for k, v in LAYER_NAME_TO_ID.items()}

#: Special: undefined layer
BL_UNDEFINED: int = 59

#: All copper layer IDs (F.Cu through B.Cu)
COPPER_LAYER_IDS: list[int] = [0] + list(range(1, 31)) + [31]


def resolve_layer(layer: int | str) -> int:
    """
    Resolve a layer specification to a numeric ID.

    Accepts:
      - An integer layer ID (returned as-is)
      - A canonical layer name string ("F.Cu", "B.Cu", "Edge.Cuts", etc.)

    Raises ValueError if the layer name is unknown.
    """
    if isinstance(layer, int):
        return layer
    if isinstance(layer, str):
        name = layer.strip()
        if name in LAYER_NAME_TO_ID:
            return LAYER_NAME_TO_ID[name]
        # Try as integer string
        try:
            return int(name)
        except ValueError:
            pass
        raise ValueError(
            f"Unknown layer name: {layer!r}. Valid names: {list(LAYER_NAME_TO_ID.keys())[:10]}..."
        )
    raise TypeError(f"Layer must be int or str, got {type(layer).__name__}")


def resolve_layers(layers: int | str | list[int | str] | None) -> list[int] | None:
    """Resolve a layer spec (single or list) to a list of IDs. None = all."""
    if layers is None:
        return None
    if isinstance(layers, (int, str)):
        return [resolve_layer(layers)]
    return [resolve_layer(l) for l in layers]


def layer_name(layer_id: int) -> str:
    """Get the canonical name for a layer ID."""
    return LAYER_ID_TO_NAME.get(layer_id, f"Layer_{layer_id}")


def is_copper_layer(layer_id: int) -> bool:
    """Check if a layer ID is a copper layer (F.Cu through B.Cu)."""
    return layer_id in COPPER_LAYER_IDS


def iter_copper_layer_ids(count: int = 32) -> Iterable[int]:
    """Iterate copper layer IDs for a given copper layer count (2-32)."""
    if count <= 2:
        return [0, 31]  # F.Cu, B.Cu
    outer = [0, 31]
    inner = list(range(1, count - 1))
    return outer[:1] + inner + outer[1:]


# ---------------------------------------------------------------------------
# Document types (for IPC API get_open_documents)
# ---------------------------------------------------------------------------

DOCTYPE_BOARD: int = 1
DOCTYPE_SCHEMATIC: int = 2
DOCTYPE_SYMBOL: int = 3
DOCTYPE_FOOTPRINT: int = 4
DOCTYPE_PROJECT: int = 5
DOCTYPE_JOBS: int = 6

DOCTYPE_NAMES: dict[int, str] = {
    DOCTYPE_BOARD: "board",
    DOCTYPE_SCHEMATIC: "schematic",
    DOCTYPE_SYMBOL: "symbol",
    DOCTYPE_FOOTPRINT: "footprint",
    DOCTYPE_PROJECT: "project",
    DOCTYPE_JOBS: "jobs",
}


def doc_type_name(dt: int) -> str:
    """Get the name for a document type."""
    return DOCTYPE_NAMES.get(dt, f"type_{dt}")


def resolve_doc_type(dt: int | str) -> int:
    """Resolve a document type from int or name string."""
    if isinstance(dt, int):
        return dt
    name_map = {v: k for k, v in DOCTYPE_NAMES.items()}
    if dt in name_map:
        return name_map[dt]
    try:
        return int(dt)
    except (ValueError, TypeError):
        raise ValueError(f"Unknown document type: {dt!r}")


# ---------------------------------------------------------------------------
# Common enums used in tool parameters
# ---------------------------------------------------------------------------

#: Plot drill shape options
DRILL_SHAPE = {"none": 0, "small": 1, "full": 2}

#: Export severity filters
SEVERITY = {"all": 0, "error": 1, "warning": 2, "exclusions": 3}

#: Output units
UNITS = {"mm": 0, "inch": 1, "mils": 2}

#: Drill origin
DRILL_ORIGIN = {"absolute": 0, "auxiliary": 1}

#: Excellon format
EXCELLON_FORMAT = {"gerber": 0, "excellon": 1}
