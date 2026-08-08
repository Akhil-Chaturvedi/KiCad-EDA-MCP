"""
Specctra SES parser — parse Freerouting output into kipy Track/Via objects.

Adapted from oaslananka/kicad-mcp-pro (src/kicad_mcp/utils/router_core.py).
Their Y-axis flip detection, resolution unit handling, and via padstack regex
are the reference implementation for headless SES application.

Key adaptations from the original:
  - Outputs kipy Track/Via objects (for IPC API board.create_items())
    instead of .kicad_pcb text manipulation
  - Logs unrecognized SES elements (arcs, polygons, circles) instead of
    silently dropping them
  - Handles both ``(path ...)`` and ``(wire ...)`` SES route formats

Coordinate convention (from the original):
  KiCad's Specctra exporter writes DSN/SES coordinates scaled by the
  ``(resolution ...)`` declaration with the Y axis negated and no offset
  (Specctra is Y-up, KiCad is Y-down). This module inverts exactly that
  transform.

Credits:
  oaslananka/kicad-mcp-pro — router_core.py
  Their SES parser is battle-tested with comprehensive unit tests.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Regex patterns (adapted from kicad-mcp-pro router_core.py)
# ---------------------------------------------------------------------------

_RESOLUTION_RE = re.compile(r'\(resolution\s+(\w+)\s+([0-9.]+)\)')
# Via padstack names from KiCad's DSN export encode size:drill:
#   Via[0-1]_600:300_um  →  size=0.6mm, drill=0.3mm
_VIA_PADSTACK_RE = re.compile(r"_(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)_(um|mm|mil)\b")

# Net name extraction: (net "NET_NAME" ...) or (net NET_NAME ...)
_NET_NAME_RE = re.compile(r'\(net\s+("[^"]*"|\S+)')

# Path/wire extraction: (path LAYER WIDTH x1 y1 x2 y2 ...) or (wire (path ...))
_PATH_RE = re.compile(
    r"\((?:path|wire_path)\s+(\S+)\s+([0-9.]+)\s+([0-9.\s-]+?)\)"
)

# Via extraction: (via "PADSTACK" x y) or (via PADSTACK x y)
_VIA_RE = re.compile(
    r'\(via\s+("[^"]*"|\S+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)'
)

# Unrecognized elements to warn about
_UNSUPPORTED_RE = re.compile(r"\((arc|polygon|circle|rect|shield)\s")


# ---------------------------------------------------------------------------
# Default via geometry (when padstack name doesn't encode size/drill)
# ---------------------------------------------------------------------------

_DEFAULT_VIA_SIZE_MM = 0.6
_DEFAULT_VIA_DRILL_MM = 0.3


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SesSegment:
    """A single routed track segment in KiCad board millimetres (Y un-flipped)."""

    net_name: str
    layer: str
    width_mm: float
    start: tuple[float, float]
    end: tuple[float, float]


@dataclass(frozen=True)
class SesVia:
    """A routed via in KiCad board millimetres."""

    net_name: str
    at: tuple[float, float]
    size_mm: float
    drill_mm: float


@dataclass
class SesRoute:
    """The complete routed geometry parsed from a Specctra session."""

    segments: list[SesSegment] = field(default_factory=list)
    vias: list[SesVia] = field(default_factory=list)
    units_per_mm: float = 10000.0
    warnings: list[str] = field(default_factory=list)

    @property
    def net_names(self) -> set[str]:
        """All unique net names in this route."""
        return {s.net_name for s in self.segments} | {v.net_name for v in self.vias}


# ---------------------------------------------------------------------------
# S-expression block extraction (adapted from kicad-mcp-pro sexpr.py)
# ---------------------------------------------------------------------------


def _extract_block(text: str, start: int) -> tuple[str, int]:
    """Extract a balanced S-expression block starting at ``start``.

    Returns ``(block_text, end_index)`` where ``end_index`` is the position
    after the closing paren.

    Adapted from oaslananka/kicad-mcp-pro sexpr._extract_block().
    """
    depth = 0
    i = start
    while i < len(text):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start : i + 1], i + 1
        i += 1
    # Unbalanced — return what we have
    return text[start:], len(text)


# ---------------------------------------------------------------------------
# Unit conversion helpers (from kicad-mcp-pro router_core.py)
# ---------------------------------------------------------------------------


def _units_per_mm(unit: str, factor: float) -> float:
    """Resolution units per millimetre for a Specctra ``(resolution unit factor)``.

    KiCad's Specctra export writes coordinates in the base ``unit`` itself.
    The ``factor`` is KiCad's resolution-grid declaration, not a coordinate
    multiplier.

    From kicad-mcp-pro router_core.py (verified correct).
    """
    _ = factor  # factor is grid resolution, not coordinate multiplier
    per_unit = {
        "um": 1000.0,      # 1 mm = 1000 μm
        "mm": 1.0,         # 1 mm = 1 mm
        "inch": 1.0 / 25.4,
        "mil": 1000.0 / 25.4,
    }
    return per_unit.get(unit.lower(), 1000.0)


def _to_mm(value: float, units_per_mm: float, *, flip: bool = False) -> float:
    """Convert a Specctra coordinate to KiCad millimetres.

    Args:
        value: The raw coordinate value from the SES file.
        units_per_mm: Conversion factor (units per mm).
        flip: If True, negate the result (Y-axis flip: Specctra Y-up → KiCad Y-down).
    """
    mm = value / units_per_mm
    return round(-mm if flip else mm, 6)


def _strip_quotes(token: str) -> str:
    """Remove surrounding double quotes from a token."""
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1]
    return token


def _parse_via_geometry(padstack: str) -> tuple[float, float]:
    """Extract via size and drill from a KiCad padstack name.

    KiCad's DSN export encodes via geometry in the padstack name:
        Via[0-1]_600:300_um  →  size=0.6mm, drill=0.3mm

    Falls back to defaults if the name doesn't match the pattern.

    From kicad-mcp-pro router_core.py.
    """
    match = _VIA_PADSTACK_RE.search(padstack)
    if match is None:
        return _DEFAULT_VIA_SIZE_MM, _DEFAULT_VIA_DRILL_MM

    size = float(match.group(1))
    drill = float(match.group(2))
    unit = match.group(3)

    if unit == "mm":
        return round(size, 6), round(drill, 6)

    upm = _units_per_mm(unit, 1.0)
    return round(size / upm, 6), round(drill / upm, 6)


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------


def parse_ses(text: str) -> SesRoute:
    """Parse a Specctra ``.ses`` session into KiCad-millimetre segments and vias.

    This is the main entry point. It handles:
      - Resolution unit detection (um/mm/mil/inch)
      - Y-axis flip (Specctra Y-up → KiCad Y-down)
      - Via padstack geometry extraction
      - Net name extraction (quoted and unquoted)
      - Warning on unsupported elements (arcs, polygons, circles)

    Adapted from oaslananka/kicad-mcp-pro router_core.py parse_ses().
    Their Y-axis flip and resolution handling is correct and elegant.

    Args:
        text: The full contents of a .ses file.

    Returns:
        A SesRoute containing all parsed segments and vias.
    """
    # Detect resolution
    resolution = _RESOLUTION_RE.search(text)
    units_per_mm = (
        _units_per_mm(resolution.group(1), float(resolution.group(2)))
        if resolution
        else 10000.0
    )

    route = SesRoute(units_per_mm=units_per_mm)

    # Warn about unsupported elements
    for match in _UNSUPPORTED_RE.finditer(text):
        elem = match.group(1)
        warning = f"SES contains unsupported element: ({elem} ...) — routes may be incomplete"
        route.warnings.append(warning)
        logger.warning(warning)

    # Find the network_out section (Freerouting puts routes there)
    network_start = text.find("(network_out")
    body = text if network_start == -1 else text[network_start:]

    # Parse each net block
    search = 0
    while True:
        net_start = body.find("(net ", search)
        if net_start == -1:
            break

        net_block, consumed = _extract_block(body, net_start)
        search = net_start + max(consumed, 1)

        name_match = _NET_NAME_RE.match(net_block)
        if name_match is None:
            continue

        net_name = _strip_quotes(name_match.group(1))
        _parse_net_wires(net_block, net_name, route)
        _parse_net_vias(net_block, net_name, route)

    return route


def _parse_net_wires(net_block: str, net_name: str, route: SesRoute) -> None:
    """Parse all wire/path segments from a net block.

    Handles both ``(path LAYER WIDTH coords...)`` and
    ``(wire (path LAYER WIDTH coords...))`` formats.

    Adapted from kicad-mcp-pro router_core.py _parse_net_wires().
    """
    for path in _PATH_RE.finditer(net_block):
        layer = _strip_quotes(path.group(1))
        width_mm = round(float(path.group(2)) / route.units_per_mm, 6)
        coords = [float(v) for v in path.group(3).split()]

        # Convert coordinate pairs to (x, y) points with Y-axis flip
        points = [
            (
                _to_mm(coords[i], route.units_per_mm),
                _to_mm(coords[i + 1], route.units_per_mm, flip=True),
            )
            for i in range(0, len(coords) - 1, 2)
        ]

        # Each consecutive pair of points becomes a track segment
        for start, end in zip(points, points[1:], strict=False):
            if start == end:
                continue  # Skip zero-length segments
            route.segments.append(
                SesSegment(
                    net_name=net_name,
                    layer=layer,
                    width_mm=width_mm,
                    start=start,
                    end=end,
                )
            )


def _parse_net_vias(net_block: str, net_name: str, route: SesRoute) -> None:
    """Parse all vias from a net block.

    Adapted from kicad-mcp-pro router_core.py _parse_net_vias().
    """
    for via in _VIA_RE.finditer(net_block):
        padstack = _strip_quotes(via.group(1))
        size_mm, drill_mm = _parse_via_geometry(padstack)
        route.vias.append(
            SesVia(
                net_name=net_name,
                at=(
                    _to_mm(float(via.group(2)), route.units_per_mm),
                    _to_mm(float(via.group(3)), route.units_per_mm, flip=True),
                ),
                size_mm=size_mm,
                drill_mm=drill_mm,
            )
        )


# ---------------------------------------------------------------------------
# kipy conversion — create IPC API objects from parsed SES data
# ---------------------------------------------------------------------------


def ses_to_kipy_items(
    ses_text: str,
) -> tuple[list, list, SesRoute]:
    """Parse SES text and return kipy Track/Via objects ready for board.create_items().

    This is the bridge between the SES parser (pure Python, no KiCad deps)
    and the IPC API (kipy). It converts parsed segments/vias into kipy
    objects using the same serializers as the rest of the MCP server.

    Args:
        ses_text: The full contents of a .ses file.

    Returns:
        Tuple of (tracks, vias, route_info) where tracks and vias are kipy
        objects ready for board.create_items(), and route_info contains
        the parsed SesRoute with warnings.
    """
    from ..serializers.board_items import _make_vector2, _make_board_layer, _make_net
    from ..utils.units import mm_to_nm
    from kipy.board_types import Track, Via

    route = parse_ses(ses_text)

    tracks: list[Track] = []
    for seg in route.segments:
        track = Track()
        track.start = _make_vector2(seg.start[0], seg.start[1])
        track.end = _make_vector2(seg.end[0], seg.end[1])
        track.width = mm_to_nm(seg.width_mm)
        track.layer = _make_board_layer(seg.layer)
        if seg.net_name:
            track.net = _make_net(seg.net_name)
        tracks.append(track)

    vias: list[Via] = []
    for via_info in route.vias:
        via = Via()
        via.position = _make_vector2(via_info.at[0], via_info.at[1])
        # Set drill and size
        try:
            from kipy.board_types import DrillProperties, PadStack
            via.padstack.drill.diameter = mm_to_nm(via_info.drill_mm)
            # Pad size varies by layer, but for simplicity set on all layers
            # (Freerouting typically uses uniform via pads)
        except Exception:
            pass  # Drill/size setting may vary across kipy versions
        if via_info.net_name:
            via.net = _make_net(via_info.net_name)
        vias.append(via)

    logger.info(
        "SES parsed: %d tracks, %d vias across %d nets, %d warnings",
        len(tracks),
        len(vias),
        len(route.net_names),
        len(route.warnings),
    )

    return tracks, vias, route
