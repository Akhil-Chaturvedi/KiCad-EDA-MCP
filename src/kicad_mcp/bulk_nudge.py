"""
Bulk-tool nudge — runtime hints for batch operations.

When the agent calls a singular tool (e.g., ``move_footprint``) 2-3 times in
10 seconds, the response includes a hint pointing at the batch variant.
This teaches the agent about efficient alternatives at runtime.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any

#: Recent tool calls: (tool_name, timestamp)
_recent_calls: deque[tuple[str, float]] = deque(maxlen=100)

#: Threshold for nudge: N calls in M seconds
_NUDGE_COUNT = 3
_NUDGE_WINDOW = 10.0  # seconds

#: Known singular→bulk tool mappings
_BULK_HINTS: dict[str, str] = {
    "kicad_board": "For multiple items, consider using create_items or update_items with a list of items in one call.",
    "kicad_schematic_edit": "For multiple components, use add_component in a loop or batch via the schematic API.",
}


def record_call(tool_name: str) -> None:
    """Record a tool invocation for nudge tracking."""
    _recent_calls.append((tool_name, time.time()))


def get_nudge(tool_name: str) -> str | None:
    """Check if a nudge should be shown for this tool.

    Returns a hint string if the tool has been called rapidly in succession,
    or None if no nudge is warranted.
    """
    now = time.time()
    # Count recent calls to this tool within the window
    recent = [
        (name, ts) for name, ts in _recent_calls
        if name == tool_name and now - ts < _NUDGE_WINDOW
    ]
    if len(recent) >= _NUDGE_COUNT:
        hint = _BULK_HINTS.get(tool_name)
        if hint:
            return hint
    return None


def maybe_add_nudge(tool_name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Add a _hint_bulk field to the result if a nudge is warranted."""
    nudge = get_nudge(tool_name)
    if nudge and isinstance(result, dict) and "data" in result and isinstance(result["data"], dict):
        result["data"]["_hint_bulk"] = nudge
    return result
