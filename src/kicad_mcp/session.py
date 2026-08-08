"""
Session persistence — durable workflow state across client restarts.

Each project gets a ``.kicad_mcp_session.json`` file that records what the
agent was working on.  On restart, the agent can resume mid-workflow.

Usage from tools::

    from .session import SessionManager

    mgr = SessionManager(project_dir)
    mgr.update_stage("placing_components", completed=3, total=7)
    state = mgr.load()  # returns last saved state
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SESSION_FILE = ".kicad_mcp_session.json"


class SessionManager:
    """Per-project session state manager."""

    def __init__(self, project_dir: str | Path) -> None:
        self.project_dir = Path(project_dir)
        self.session_file = self.project_dir / _SESSION_FILE

    def load(self) -> dict[str, Any]:
        """Load the current session state."""
        if not self.session_file.exists():
            return {}
        try:
            return json.loads(self.session_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Failed to load session: %s", e)
            return {}

    def save(self, state: dict[str, Any]) -> None:
        """Save session state."""
        state["last_updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        state["last_updated_epoch"] = time.time()
        try:
            self.session_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception as e:
            logger.warning("Failed to save session: %s", e)

    def update_stage(
        self,
        stage: str,
        completed: int | None = None,
        total: int | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Update the current workflow stage."""
        state = self.load()
        state["current_stage"] = stage
        if completed is not None:
            state["stage_completed"] = completed
        if total is not None:
            state["stage_total"] = total
        if notes:
            state["stage_notes"] = notes
        # Track stage history
        history = state.get("stage_history", [])
        history.append({
            "stage": stage,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "completed": completed,
            "total": total,
        })
        state["stage_history"] = history[-50:]  # Keep last 50
        self.save(state)
        return state

    def complete_stage(self, stage: str, result: str = "ok") -> dict[str, Any]:
        """Mark a stage as complete."""
        state = self.load()
        completed = state.get("completed_stages", [])
        completed.append({"stage": stage, "result": result, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")})
        state["completed_stages"] = completed
        state["current_stage"] = None
        self.save(state)
        return state

    def get_resume_hint(self) -> str:
        """Get a plain-language hint about where to resume."""
        state = self.load()
        if not state:
            return "No previous session found. Start a new workflow."
        stage = state.get("current_stage")
        if not stage:
            completed = state.get("completed_stages", [])
            if completed:
                return f"All stages complete. Last completed: {completed[-1]['stage']}"
            return "Session exists but no active stage."
        completed = state.get("stage_completed", 0)
        total = state.get("stage_total", 0)
        notes = state.get("stage_notes", "")
        hint = f"Resume at stage '{stage}'"
        if total:
            hint += f" ({completed}/{total} done)"
        if notes:
            hint += f": {notes}"
        return hint

    def clear(self) -> None:
        """Clear session state."""
        if self.session_file.exists():
            self.session_file.unlink()
