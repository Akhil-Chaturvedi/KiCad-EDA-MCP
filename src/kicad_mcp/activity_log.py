"""
Activity logging — audit trail for tool invocations.

Every tool call is appended to a CSV log with timestamp, tool name, duration,
success/failure, and response size.  This provides debugging, performance
profiling, and accountability for AI-driven design mutations.

The log is written to the directory specified by ``KICAD_MCP_LOG_FILE`` or
defaults to ``~/.cache/kicad-eda-mcp/activity.log``.
"""

from __future__ import annotations

import csv
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Default activity log location.
_DEFAULT_LOG_DIR = Path.home() / ".cache" / "kicad-eda-mcp"
_LOG_FILE: Path | None = None


def _get_log_file() -> Path:
    """Get the activity log file path, creating parent dirs if needed."""
    global _LOG_FILE
    if _LOG_FILE is not None:
        return _LOG_FILE
    log_dir = _DEFAULT_LOG_DIR
    env_log = os.environ.get("KICAD_MCP_ACTIVITY_LOG", "")
    if env_log:
        log_dir = Path(env_log).parent
        _LOG_FILE = Path(env_log)
    else:
        log_dir.mkdir(parents=True, exist_ok=True)
        _LOG_FILE = log_dir / "activity.log"
    return _LOG_FILE


def log_activity(
    tool_name: str,
    operation: str = "",
    duration_ms: int = 0,
    success: bool = True,
    error: str = "",
    response_size: int = 0,
) -> None:
    """Append a single activity record to the CSV log.

    Args:
        tool_name: The MCP tool/router name that was called.
        operation: The operation within the router (empty for standalone tools).
        duration_ms: Wall-clock duration in milliseconds.
        success: Whether the call succeeded.
        error: Error message if failed.
        response_size: Size of the response in bytes (approximate).
    """
    try:
        log_file = _get_log_file()
        write_header = not log_file.exists() or log_file.stat().st_size == 0
        with open(log_file, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow([
                    "timestamp", "timestamp_iso", "tool", "operation",
                    "duration_ms", "success", "error", "response_size",
                ])
            writer.writerow([
                f"{time.time():.3f}",
                time.strftime("%Y-%m-%d %H:%M:%S"),
                tool_name,
                operation,
                duration_ms,
                success,
                error[:200],
                response_size,
            ])
    except Exception as e:
        logger.debug("Failed to write activity log: %s", e)


def get_activity_summary(last_n: int = 100) -> dict[str, Any]:
    """Get a summary of recent activity.

    Args:
        last_n: Number of recent entries to analyze.

    Returns:
        Summary dict with counts, success rate, slowest calls, etc.
    """
    log_file = _get_log_file()
    if not log_file.exists():
        return {"total_entries": 0, "message": "No activity logged yet"}

    entries = []
    try:
        with open(log_file, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            entries = list(reader)
    except Exception:
        return {"total_entries": 0, "message": "Failed to read activity log"}

    if not entries:
        return {"total_entries": 0}

    recent = entries[-last_n:]
    total = len(entries)
    successes = sum(1 for e in recent if e.get("success") == "True")
    failures = len(recent) - successes

    # Tool frequency
    tool_counts: dict[str, int] = {}
    for e in recent:
        tool = e.get("tool", "unknown")
        tool_counts[tool] = tool_counts.get(tool, 0) + 1

    # Slowest calls
    slow = sorted(recent, key=lambda e: int(e.get("duration_ms", 0)), reverse=True)[:5]

    return {
        "total_entries": total,
        "analyzed": len(recent),
        "success_rate": f"{successes}/{len(recent)} ({successes * 100 // max(len(recent), 1)}%)",
        "failure_count": failures,
        "most_used_tools": dict(sorted(tool_counts.items(), key=lambda x: -x[1])[:10]),
        "slowest_calls": [
            {"tool": e.get("tool"), "operation": e.get("operation"),
             "duration_ms": e.get("duration_ms"), "timestamp": e.get("timestamp_iso")}
            for e in slow
        ],
    }
