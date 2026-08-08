"""
Tests for the force-directed placement engine and utility modules.
"""

import json
import time
from pathlib import Path

import pytest

from kicad_mcp.tools.placement import (
    _PlacementNode,
    _force_directed_placement,
    _build_connectivity,
    _resolve_overlaps,
    _classify_footprint,
)


class TestPlacementNode:
    def test_node_creation(self):
        node = _PlacementNode("R1", 10.0, 20.0)
        assert node.ref == "R1"
        assert node.x == 10.0
        assert node.y == 20.0
        assert node.vx == 0.0
        assert node.vy == 0.0

    def test_node_with_dimensions(self):
        node = _PlacementNode("U1", 50, 50, w=10, h=8, group=0)
        assert node.width == 10
        assert node.height == 8
        assert node.group == 0


class TestClassifyFootprint:
    def test_ic_classification(self):
        assert _classify_footprint("U1") == 0
        assert _classify_footprint("IC3") == 0

    def test_connector_classification(self):
        assert _classify_footprint("J1") == 1
        assert _classify_footprint("P2") == 1
        assert _classify_footprint("CN1") == 1

    def test_passive_classification(self):
        assert _classify_footprint("R1") == 2
        assert _classify_footprint("C5") == 2
        assert _classify_footprint("L2") == 2
        assert _classify_footprint("D1") == 2
        assert _classify_footprint("Q3") == 2

    def test_power_classification(self):
        assert _classify_footprint("F1") == 3
        assert _classify_footprint("Y1") == 3

    def test_other_classification(self):
        assert _classify_footprint("BT1") == 4
        assert _classify_footprint("") == 4


class TestForceDirectedPlacement:
    def test_connected_nodes_move_closer(self):
        """Two connected nodes should end up closer than they started."""
        nodes = [
            _PlacementNode("U1", 10.0, 50.0),
            _PlacementNode("U2", 90.0, 50.0),
        ]
        connectivity = {"U1": {"U2": 3}, "U2": {"U1": 3}}
        initial_dist = abs(nodes[0].x - nodes[1].x)

        _force_directed_placement(nodes, connectivity, 100, 100, 5, iterations=50)

        final_dist = abs(nodes[0].x - nodes[1].x)
        assert final_dist < initial_dist, "Connected nodes should move closer"

    def test_unconnected_nodes_stay_apart(self):
        """Unconnected nodes should maintain distance due to repulsion."""
        nodes = [
            _PlacementNode("R1", 45.0, 50.0),
            _PlacementNode("R2", 55.0, 50.0),
        ]
        connectivity = {"R1": {}, "R2": {}}

        _force_directed_placement(nodes, connectivity, 100, 100, 5, iterations=50)

        dist = abs(nodes[0].x - nodes[1].x)
        assert dist > 0.1, "Nodes should not collapse to same point"

    def test_boundary_constraints(self):
        """Nodes should stay within board boundaries."""
        nodes = [
            _PlacementNode("U1", 50, 50),
            _PlacementNode("U2", 51, 51),
        ]
        connectivity = {"U1": {"U2": 1}, "U2": {"U1": 1}}

        _force_directed_placement(nodes, connectivity, 100, 80, 5, iterations=100)

        for node in nodes:
            assert 5 <= node.x <= 95, f"Node {node.ref} x={node.x} outside board"
            assert 5 <= node.y <= 75, f"Node {node.ref} y={node.y} outside board"

    def test_grid_snapping(self):
        """Positions should be snapped to 1.27mm grid."""
        nodes = [_PlacementNode("U1", 50.3, 50.7)]
        connectivity = {"U1": {}}

        _force_directed_placement(nodes, connectivity, 100, 100, 5, iterations=1)

        # 1.27mm grid
        assert nodes[0].x % 1.27 < 0.01 or abs(nodes[0].x % 1.27 - 1.27) < 0.01
        assert nodes[0].y % 1.27 < 0.01 or abs(nodes[0].y % 1.27 - 1.27) < 0.01

    def test_single_node_no_crash(self):
        """Single node should not crash the algorithm."""
        nodes = [_PlacementNode("U1", 50, 50)]
        connectivity = {"U1": {}}
        _force_directed_placement(nodes, connectivity, 100, 100, 5, iterations=10)

    def test_empty_nodes_no_crash(self):
        """Empty node list should not crash."""
        _force_directed_placement([], {}, 100, 100, 5, iterations=10)


class TestResolveOverlaps:
    def test_overlapping_nodes_pushed_apart(self):
        nodes = [
            _PlacementNode("R1", 50, 50, w=5, h=5),
            _PlacementNode("R2", 50, 50, w=5, h=5),  # Exact overlap
        ]
        _resolve_overlaps(nodes, 1.27)
        dist = ((nodes[0].x - nodes[1].x) ** 2 + (nodes[0].y - nodes[1].y) ** 2) ** 0.5
        assert dist > 1.0, "Overlapping nodes should be pushed apart"

    def test_non_overlapping_nodes_unchanged(self):
        nodes = [
            _PlacementNode("R1", 10, 10, w=2, h=2),
            _PlacementNode("R2", 90, 90, w=2, h=2),
        ]
        original_pos = [(n.x, n.y) for n in nodes]
        _resolve_overlaps(nodes, 1.27)
        for i, node in enumerate(nodes):
            assert (node.x, node.y) == original_pos[i]


class TestBuildConnectivity:
    def test_connectivity_from_nets_data(self):
        footprints = [{"ref": "U1"}, {"ref": "R1"}, {"ref": "R2"}]
        nets_data = [
            {"name": "VCC", "pads": [{"reference": "U1"}, {"reference": "R1"}]},
            {"name": "GND", "pads": [{"reference": "U1"}, {"reference": "R2"}]},
        ]
        connectivity = _build_connectivity(footprints, nets_data)
        assert connectivity["U1"]["R1"] == 1
        assert connectivity["U1"]["R2"] == 1
        assert connectivity["R1"]["U1"] == 1

    def test_no_connections(self):
        footprints = [{"ref": "U1"}, {"ref": "U2"}]
        connectivity = _build_connectivity(footprints, [])
        assert connectivity["U1"] == {}
        assert connectivity["U2"] == {}


class TestSessionManager:
    def test_session_save_load(self, tmp_path):
        from kicad_mcp.session import SessionManager

        mgr = SessionManager(tmp_path)
        mgr.save({"current_stage": "routing", "stage_completed": 3})
        loaded = mgr.load()
        assert loaded["current_stage"] == "routing"
        assert loaded["stage_completed"] == 3

    def test_session_update_stage(self, tmp_path):
        from kicad_mcp.session import SessionManager

        mgr = SessionManager(tmp_path)
        mgr.update_stage("placement", completed=5, total=10)
        loaded = mgr.load()
        assert loaded["current_stage"] == "placement"
        assert loaded["stage_completed"] == 5
        assert loaded["stage_total"] == 10

    def test_session_complete_stage(self, tmp_path):
        from kicad_mcp.session import SessionManager

        mgr = SessionManager(tmp_path)
        mgr.update_stage("routing")
        mgr.complete_stage("routing", result="ok")
        loaded = mgr.load()
        assert loaded["current_stage"] is None
        assert len(loaded["completed_stages"]) == 1

    def test_session_resume_hint(self, tmp_path):
        from kicad_mcp.session import SessionManager

        mgr = SessionManager(tmp_path)
        assert "No previous session" in mgr.get_resume_hint()

        mgr.update_stage("routing", completed=2, total=5)
        hint = mgr.get_resume_hint()
        assert "routing" in hint
        assert "2/5" in hint

    def test_session_clear(self, tmp_path):
        from kicad_mcp.session import SessionManager

        mgr = SessionManager(tmp_path)
        mgr.save({"test": True})
        mgr.clear()
        assert mgr.load() == {}


class TestTTLCache:
    def test_cache_returns_cached_within_ttl(self):
        from kicad_mcp.utils.ttl_cache import ttl_cache

        call_count = 0

        @ttl_cache(ttl_seconds=1.0)
        def expensive_func(x):
            nonlocal call_count
            call_count += 1
            return x * 2

        assert expensive_func(5) == 10
        assert expensive_func(5) == 10  # Cached
        assert call_count == 1

    def test_cache_expires_after_ttl(self):
        from kicad_mcp.utils.ttl_cache import ttl_cache

        call_count = 0

        @ttl_cache(ttl_seconds=0.05)
        def func(x):
            nonlocal call_count
            call_count += 1
            return x

        func(1)
        func(1)  # Cached
        assert call_count == 1
        time.sleep(0.06)
        func(1)  # Cache expired
        assert call_count == 2

    def test_cache_different_args(self):
        from kicad_mcp.utils.ttl_cache import ttl_cache

        @ttl_cache(ttl_seconds=1.0)
        def func(x, y=0):
            return x + y

        assert func(1) == 1
        assert func(1, y=2) == 3  # Different args, not cached
        assert func(1) == 1  # Still cached


class TestBulkNudge:
    def test_record_and_nudge(self):
        from kicad_mcp import bulk_nudge

        bulk_nudge._recent_calls.clear()
        # Record 3 calls in rapid succession
        for _ in range(3):
            bulk_nudge.record_call("kicad_board")

        nudge = bulk_nudge.get_nudge("kicad_board")
        assert nudge is not None
        assert "batch" in nudge.lower() or "multiple" in nudge.lower()

    def test_no_nudge_for_single_call(self):
        from kicad_mcp import bulk_nudge

        bulk_nudge._recent_calls.clear()
        bulk_nudge.record_call("kicad_board")
        assert bulk_nudge.get_nudge("kicad_board") is None

    def test_maybe_add_nudge_to_result(self):
        from kicad_mcp import bulk_nudge

        bulk_nudge._recent_calls.clear()
        for _ in range(3):
            bulk_nudge.record_call("kicad_board")

        result = {"ok": True, "data": {"some": "data"}}
        result = bulk_nudge.maybe_add_nudge("kicad_board", result)
        assert "_hint_bulk" in result["data"]


class TestActivityLog:
    def test_log_and_summary(self, tmp_path, monkeypatch):
        from kicad_mcp import activity_log

        # Point log to temp dir
        log_file = tmp_path / "activity.log"
        monkeypatch.setattr(activity_log, "_LOG_FILE", log_file)

        activity_log.log_activity("kicad_board", operation="get_info", duration_ms=50, success=True)
        activity_log.log_activity("kicad_board", operation="drc", duration_ms=200, success=False, error="timeout")
        activity_log.log_activity("kicad_calculator", operation="track_width", duration_ms=10, success=True)

        assert log_file.exists()

        summary = activity_log.get_activity_summary()
        assert summary["total_entries"] == 3
        assert summary["analyzed"] == 3
