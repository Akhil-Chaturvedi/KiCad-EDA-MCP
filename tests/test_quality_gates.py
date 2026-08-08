"""
Tests for the quality gates router.

Tests cover:
- Gate result structure (PASS/FAIL/BLOCKED)
- DRC/ERC integration (mocked)
- Checkpoint create/restore/list
- DRC progress tracking
- Bus syntax help
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kicad_mcp.tools.quality_gates import (
    _gate_pass,
    _gate_fail,
    _record_drc_history,
    _DRC_HISTORY_FILE,
    _CHECKPOINT_DIR,
)


class TestGateHelpers:
    """Test the gate result builders."""

    def test_gate_pass_structure(self):
        result = _gate_pass("test_gate", [{"check": "foo", "passed": True}])
        assert result["ok"] is True
        assert result["data"]["status"] == "PASS"
        assert result["data"]["gate"] == "test_gate"
        assert len(result["data"]["checks"]) == 1

    def test_gate_fail_structure(self):
        blocking = [{"check": "drc", "severity": "error", "count": 5}]
        result = _gate_fail("test_gate", [{"check": "drc", "passed": False, "count": 5}], blocking)
        assert result["ok"] is True
        assert result["data"]["status"] == "BLOCKED"
        assert len(result["data"]["blocking_issues"]) == 1

    def test_gate_fail_no_blocking_is_fail_not_blocked(self):
        result = _gate_fail("test_gate", [{"check": "x", "passed": False}], [])
        assert result["data"]["status"] == "FAIL"


class TestDRCHistory:
    """Test DRC progress tracking."""

    def test_record_and_read_history(self, tmp_path):
        pcb_file = str(tmp_path / "test.kicad_pcb")
        Path(pcb_file).write_text("(kicad_pcb)")

        _record_drc_history(pcb_file, 5, [{"type": "clearance"}])
        _record_drc_history(pcb_file, 3, [{"type": "clearance"}, {"type": "width"}])

        history_file = tmp_path / _DRC_HISTORY_FILE
        assert history_file.exists()
        history = json.loads(history_file.read_text())
        assert len(history) == 2
        assert history[0]["violation_count"] == 5
        assert history[1]["violation_count"] == 3

    def test_history_trimmed(self, tmp_path):
        pcb_file = str(tmp_path / "test.kicad_pcb")
        Path(pcb_file).write_text("(kicad_pcb)")

        for i in range(60):
            _record_drc_history(pcb_file, i, [])

        history_file = tmp_path / _DRC_HISTORY_FILE
        history = json.loads(history_file.read_text())
        assert len(history) == 50  # _MAX_HISTORY


class TestCheckpoint:
    """Test project checkpoint/restore."""

    @pytest.mark.asyncio
    async def test_checkpoint_creates_backup(self, tmp_path):
        from kicad_mcp.tools.quality_gates import kicad_quality_gates

        # Create a fake project
        (tmp_path / "test.kicad_pcb").write_text("(kicad_pcb)")
        (tmp_path / "test.kicad_sch").write_text("(kicad_sch)")

        result = await kicad_quality_gates(
            operation="project_checkpoint",
            project_dir=str(tmp_path),
            label="test",
        )
        assert result["ok"] is True
        assert result["data"]["file_count"] == 2

        # Verify checkpoint directory exists
        cp_dir = tmp_path / _CHECKPOINT_DIR
        assert cp_dir.is_dir()
        checkpoints = list(cp_dir.iterdir())
        assert len(checkpoints) == 1

    @pytest.mark.asyncio
    async def test_list_checkpoints(self, tmp_path):
        from kicad_mcp.tools.quality_gates import kicad_quality_gates

        (tmp_path / "test.kicad_pcb").write_text("(kicad_pcb)")

        # Create two checkpoints
        await kicad_quality_gates(operation="project_checkpoint", project_dir=str(tmp_path), label="first")
        await kicad_quality_gates(operation="project_checkpoint", project_dir=str(tmp_path), label="second")

        result = await kicad_quality_gates(operation="project_list_checkpoints", project_dir=str(tmp_path))
        assert result["ok"] is True
        assert result["data"]["count"] == 2

    @pytest.mark.asyncio
    async def test_restore_checkpoint(self, tmp_path):
        from kicad_mcp.tools.quality_gates import kicad_quality_gates

        # Create project and checkpoint
        pcb = tmp_path / "test.kicad_pcb"
        pcb.write_text("original content")
        cp_result = await kicad_quality_gates(
            operation="project_checkpoint", project_dir=str(tmp_path), label="v1"
        )
        cp_id = cp_result["data"]["checkpoint_id"]

        # Modify the file
        pcb.write_text("modified content")

        # Restore
        result = await kicad_quality_gates(
            operation="project_restore_checkpoint",
            project_dir=str(tmp_path),
            checkpoint_id=cp_id,
        )
        assert result["ok"] is True
        assert pcb.read_text() == "original content"


class TestBusSyntaxHelp:
    """Test bus syntax help."""

    @pytest.mark.asyncio
    async def test_bus_syntax_help(self):
        from kicad_mcp.tools.quality_gates import kicad_quality_gates

        result = await kicad_quality_gates(operation="bus_syntax_help")
        assert result["ok"] is True
        assert "syntax" in result["data"]
        assert "examples" in result["data"]
        assert "tips" in result["data"]
        assert len(result["data"]["examples"]) > 0
