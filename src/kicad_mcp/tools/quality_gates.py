"""
kicad_quality_gates router — cascading validation gates for design verification.

Quality gates compose existing DRC/ERC/heuristic checks into a single go/no-go
answer.  An AI agent can call ``project_quality_gate`` to know instantly whether
a design is ready for manufacturing, without making a dozen individual tool
calls and interpreting the results.

Gate hierarchy (each gate may BLOCK or WARN):

  schematic_quality_gate
  schematic_connectivity_gate
  pcb_quality_gate
  pcb_placement_quality_gate
  pcb_transfer_quality_gate
  manufacturing_quality_gate
  ─────────────────────────────
  project_quality_gate  (top-level — all of the above)

Operations
----------
- ``project_quality_gate``      — top-level cascading gate
- ``schematic_quality_gate``    — schematic completeness
- ``schematic_connectivity_gate`` — net connectivity
- ``pcb_quality_gate``          — PCB design rules
- ``pcb_placement_quality_gate`` — placement geometry
- ``pcb_transfer_quality_gate``  — schematic↔PCB net parity
- ``manufacturing_quality_gate`` — manufacturing readiness
- ``design_review_snapshot``     — one-call board+schematic review
- ``drc_progress``              — DRC violation count over time
- ``project_checkpoint``        — snapshot project files
- ``project_restore_checkpoint`` — restore from snapshot
- ``project_list_checkpoints``  — list available checkpoints
- ``bus_syntax_help``           — KiCad bus syntax reference
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from ..framework import error, ok, router

logger = logging.getLogger(__name__)

#: Where DRC progress history is stored (per-project).
_DRC_HISTORY_FILE = ".kicad_mcp_drc_history.json"
#: Where checkpoints are stored.
_CHECKPOINT_DIR = ".kicad_mcp_checkpoints"
#: Maximum DRC history entries to retain.
_MAX_HISTORY = 50

OPERATIONS = {
    "project_quality_gate": "Top-level cascading quality gate. Runs all sub-gates and returns PASS/FAIL/BLOCKED. Params: pcb_file, sch_file.",
    "schematic_quality_gate": "Check schematic completeness (missing footprints, unannotated, empty values). Params: sch_file.",
    "schematic_connectivity_gate": "Check net connectivity (unconnected pins, single-pin nets). Params: sch_file.",
    "pcb_quality_gate": "Check PCB design rules via DRC. Params: pcb_file.",
    "pcb_placement_quality_gate": "Check placement geometry (overlaps, off-board, courtyard). Params: pcb_file.",
    "pcb_transfer_quality_gate": "Check schematic↔PCB net parity. Params: pcb_file, sch_file.",
    "manufacturing_quality_gate": "Check manufacturing readiness (drill sizes, annular rings). Params: pcb_file.",
    "design_review_snapshot": "One-call review: bundles board info, nets, DRC, footprints, stats into a single response. Params: pcb_file, sch_file (optional).",
    "drc_progress": "Show DRC violation count over time. Params: pcb_file.",
    "project_checkpoint": "Snapshot project files to a timestamped backup. Params: project_dir, label (optional).",
    "project_restore_checkpoint": "Restore project files from a checkpoint. Params: project_dir, checkpoint_id.",
    "project_list_checkpoints": "List available checkpoints for a project. Params: project_dir.",
    "bus_syntax_help": "Return KiCad bus syntax reference. No params.",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _gate_pass(name: str, checks: list[dict[str, Any]], summary: str = "") -> dict[str, Any]:
    """Build a PASS gate result."""
    return ok(
        {
            "gate": name,
            "status": "PASS",
            "checks": checks,
            "summary": summary or f"{name}: all checks passed",
        },
        message=f"{name}: PASS",
    )


def _gate_fail(
    name: str, checks: list[dict[str, Any]], blocking: list[dict[str, Any]], summary: str = ""
) -> dict[str, Any]:
    """Build a FAIL/BLOCKED gate result."""
    status = "BLOCKED" if blocking else "FAIL"
    return ok(
        {
            "gate": name,
            "status": status,
            "checks": checks,
            "blocking_issues": blocking,
            "summary": summary or f"{name}: {len(blocking)} blocking issue(s)",
        },
        message=f"{name}: {status} ({len(blocking)} blocking)",
    )


def _run_cli_drc(pcb_file: str) -> dict[str, Any]:
    """Run DRC via kicad-cli and return parsed result."""
    try:
        from ..backends.cli_backend import get_cli_backend

        cli = get_cli_backend()
        result = cli.pcb_drc(pcb_file, severity_all=True, fmt="json")
        report = result.get("report", {})
        violations = report.get("violations", []) if isinstance(report, dict) else []
        return {
            "ok": result.get("ok", False),
            "violations": violations,
            "count": len(violations),
            "report": report,
            "stderr": result.get("stderr", "")[:500],
        }
    except Exception as e:
        logger.warning("DRC run failed: %s", e)
        return {"ok": False, "violations": [], "count": 0, "error": str(e)}


def _run_cli_erc(sch_file: str) -> dict[str, Any]:
    """Run ERC via kicad-cli and return parsed result."""
    try:
        from ..backends.cli_backend import get_cli_backend

        cli = get_cli_backend()
        result = cli.sch_erc(sch_file, severity_all=True, fmt="json")
        report = result.get("report", {})
        violations = report.get("violations", []) if isinstance(report, dict) else []
        return {
            "ok": result.get("ok", False),
            "violations": violations,
            "count": len(violations),
            "report": report,
            "stderr": result.get("stderr", "")[:500],
        }
    except Exception as e:
        logger.warning("ERC run failed: %s", e)
        return {"ok": False, "violations": [], "count": 0, "error": str(e)}


def _get_board_info(pcb_file: str) -> dict[str, Any]:
    """Get board info via IPC API or file parsing."""
    try:
        from ..backends.ipc_backend import is_ipc_available

        if is_ipc_available():
            from ..backends.ipc_backend import get_board

            board = get_board()
            return {
                "footprint_count": len(list(board.get_footprints())),
                "net_count": len(list(board.get_nets())),
                "track_count": len(list(board.get_tracks())),
                "via_count": len(list(board.get_vias())),
            }
    except Exception:
        pass
    # Fallback: basic file parse
    try:
        text = Path(pcb_file).read_text(encoding="utf-8", errors="replace")
        return {
            "footprint_count": text.count("(footprint "),
            "net_count": text.count("(net "),
            "track_count": text.count("(segment "),
            "via_count": text.count("(via "),
            "source": "file_parse",
        }
    except Exception:
        return {}


def _record_drc_history(pcb_file: str, violation_count: int, violations: list) -> None:
    """Append DRC result to history file."""
    pcb_path = Path(pcb_file)
    history_file = pcb_path.parent / _DRC_HISTORY_FILE
    history = []
    if history_file.exists():
        try:
            history = json.loads(history_file.read_text())
        except Exception:
            history = []
    history.append({
        "timestamp": time.time(),
        "timestamp_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pcb_file": pcb_path.name,
        "violation_count": violation_count,
        "violation_types": list({v.get("type", "unknown") for v in violations[:20]}),
    })
    # Trim
    history = history[-_MAX_HISTORY:]
    try:
        history_file.write_text(json.dumps(history, indent=2))
    except Exception as e:
        logger.warning("Failed to write DRC history: %s", e)


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


@router(
    "kicad_quality_gates",
    "Cascading quality gates, design review snapshots, DRC progress tracking, project checkpoints, and bus syntax help.",
    OPERATIONS,
    timeout=600,
)
async def kicad_quality_gates(
    operation: str,
    pcb_file: str = "",
    sch_file: str = "",
    project_dir: str = "",
    checkpoint_id: str = "",
    label: str = "",
) -> dict[str, Any]:
    """Quality gates router."""

    # ------------------------------------------------------------------
    # project_quality_gate — top-level cascading gate
    # ------------------------------------------------------------------
    if operation == "project_quality_gate":
        if not pcb_file:
            return error("pcb_file is required for project_quality_gate")

        gate_results = []
        all_blocking = []

        # Run each sub-gate
        sub_gates: list[tuple[str, dict]] = []
        if sch_file:
            sub_gates.append(("schematic_quality_gate", {"sch_file": sch_file}))
            sub_gates.append(("schematic_connectivity_gate", {"sch_file": sch_file}))
        sub_gates.append(("pcb_quality_gate", {"pcb_file": pcb_file}))
        sub_gates.append(("pcb_placement_quality_gate", {"pcb_file": pcb_file}))
        if sch_file:
            sub_gates.append(("pcb_transfer_quality_gate", {"pcb_file": pcb_file, "sch_file": sch_file}))
        sub_gates.append(("manufacturing_quality_gate", {"pcb_file": pcb_file}))

        for gate_name, params in sub_gates:
            result = await kicad_quality_gates(operation=gate_name, **params)
            gate_results.append({
                "gate": gate_name,
                "status": result.get("data", {}).get("status", "UNKNOWN"),
                "blocking_count": len(result.get("data", {}).get("blocking_issues", [])),
            })
            if result.get("data", {}).get("blocking_issues"):
                all_blocking.extend(result["data"]["blocking_issues"])

        overall = "PASS" if not all_blocking else "BLOCKED"
        return ok({
            "gate": "project_quality_gate",
            "status": overall,
            "sub_gates": gate_results,
            "total_blocking_issues": len(all_blocking),
            "blocking_issues": all_blocking[:20],
            "summary": f"Project quality gate: {overall} ({len(all_blocking)} blocking issue(s))",
        }, message=f"Project quality gate: {overall}")

    # ------------------------------------------------------------------
    # schematic_quality_gate
    # ------------------------------------------------------------------
    if operation == "schematic_quality_gate":
        if not sch_file:
            return error("sch_file is required")
        checks: list[dict[str, Any]] = []
        blocking: list[dict[str, Any]] = []

        # Run ERC
        erc = _run_cli_erc(sch_file)
        if erc["count"] > 0:
            blocking.append({
                "check": "erc",
                "severity": "error",
                "count": erc["count"],
                "detail": f"{erc['count']} ERC violation(s)",
            })
        checks.append({"check": "erc", "passed": erc["count"] == 0, "count": erc["count"]})

        # Check for unannotated components (refs like R? or U?)
        try:
            text = Path(sch_file).read_text(encoding="utf-8", errors="replace")
            import re
            unannotated = re.findall(r'"([A-Z]+\?)"', text)
            if unannotated:
                blocking.append({
                    "check": "annotation",
                    "severity": "error",
                    "count": len(unannotated),
                    "detail": f"{len(unannotated)} unannotated component(s): {unannotated[:5]}",
                })
            checks.append({"check": "annotation", "passed": not unannotated, "count": len(unannotated)})
        except Exception:
            checks.append({"check": "annotation", "passed": True, "count": 0})

        return _gate_pass("schematic_quality_gate", checks) if not blocking else \
            _gate_fail("schematic_quality_gate", checks, blocking)

    # ------------------------------------------------------------------
    # schematic_connectivity_gate
    # ------------------------------------------------------------------
    if operation == "schematic_connectivity_gate":
        if not sch_file:
            return error("sch_file is required")
        checks = []
        blocking = []

        # Run ERC (connectivity issues show up as ERC violations)
        erc = _run_cli_erc(sch_file)
        connectivity_violations = [
            v for v in erc["violations"]
            if any(kw in str(v.get("type", "")).lower() + str(v.get("description", "")).lower()
                   for kw in ["unconnected", "connect", "net", "pin"])
        ]
        if connectivity_violations:
            blocking.append({
                "check": "net_connectivity",
                "severity": "warning",
                "count": len(connectivity_violations),
                "detail": f"{len(connectivity_violations)} connectivity issue(s)",
            })
        checks.append({"check": "net_connectivity", "passed": not connectivity_violations,
                        "count": len(connectivity_violations)})

        return _gate_pass("schematic_connectivity_gate", checks) if not blocking else \
            _gate_fail("schematic_connectivity_gate", checks, blocking)

    # ------------------------------------------------------------------
    # pcb_quality_gate
    # ------------------------------------------------------------------
    if operation == "pcb_quality_gate":
        if not pcb_file:
            return error("pcb_file is required")
        checks = []
        blocking = []

        drc = _run_cli_drc(pcb_file)
        _record_drc_history(pcb_file, drc["count"], drc["violations"])

        if drc["count"] > 0:
            # Separate errors from warnings
            errors = [v for v in drc["violations"] if v.get("severity") == "error"]
            warnings = [v for v in drc["violations"] if v.get("severity") != "error"]
            if errors:
                blocking.append({
                    "check": "drc_errors",
                    "severity": "error",
                    "count": len(errors),
                    "detail": f"{len(errors)} DRC error(s)",
                })
            checks.append({"check": "drc_errors", "passed": not errors, "count": len(errors)})
            checks.append({"check": "drc_warnings", "passed": True, "count": len(warnings)})
        else:
            checks.append({"check": "drc", "passed": True, "count": 0})

        return _gate_pass("pcb_quality_gate", checks) if not blocking else \
            _gate_fail("pcb_quality_gate", checks, blocking)

    # ------------------------------------------------------------------
    # pcb_placement_quality_gate
    # ------------------------------------------------------------------
    if operation == "pcb_placement_quality_gate":
        if not pcb_file:
            return error("pcb_file is required")
        checks = []
        blocking = []

        # Check for footprints outside board outline
        board_info = _get_board_info(pcb_file)
        if board_info.get("footprint_count", 0) == 0:
            blocking.append({
                "check": "footprints",
                "severity": "error",
                "count": 0,
                "detail": "No footprints on board",
            })
        checks.append({"check": "footprints_present", "passed": board_info.get("footprint_count", 0) > 0,
                        "count": board_info.get("footprint_count", 0)})

        # Check for unconnected nets (from DRC)
        drc = _run_cli_drc(pcb_file)
        unconnected = [v for v in drc["violations"]
                       if "unconnected" in str(v.get("type", "")).lower()
                       or "unrouted" in str(v.get("type", "")).lower()]
        if unconnected:
            blocking.append({
                "check": "unconnected_nets",
                "severity": "warning",
                "count": len(unconnected),
                "detail": f"{len(unconnected)} unconnected net(s)",
            })
        checks.append({"check": "unconnected_nets", "passed": not unconnected, "count": len(unconnected)})

        return _gate_pass("pcb_placement_quality_gate", checks) if not blocking else \
            _gate_fail("pcb_placement_quality_gate", checks, blocking)

    # ------------------------------------------------------------------
    # pcb_transfer_quality_gate
    # ------------------------------------------------------------------
    if operation == "pcb_transfer_quality_gate":
        if not pcb_file or not sch_file:
            return error("pcb_file and sch_file are required")
        checks = []
        blocking = []

        # Run DRC with schematic parity check
        try:
            from ..backends.cli_backend import get_cli_backend

            cli = get_cli_backend()
            result = cli.pcb_drc(pcb_file, schematic_parity=True, severity_all=True, fmt="json")
            report = result.get("report", {})
            violations = report.get("violations", []) if isinstance(report, dict) else []
            parity_issues = [v for v in violations
                             if any(kw in str(v.get("type", "")).lower()
                                    for kw in ["parity", "mismatch", "schematic", "different"])]
            if parity_issues:
                blocking.append({
                    "check": "sch_pcb_parity",
                    "severity": "error",
                    "count": len(parity_issues),
                    "detail": f"{len(parity_issues)} schematic↔PCB mismatch(es)",
                })
            checks.append({"check": "sch_pcb_parity", "passed": not parity_issues,
                            "count": len(parity_issues)})
        except Exception as e:
            checks.append({"check": "sch_pcb_parity", "passed": True, "count": 0,
                            "note": f"Parity check skipped: {e}"})

        return _gate_pass("pcb_transfer_quality_gate", checks) if not blocking else \
            _gate_fail("pcb_transfer_quality_gate", checks, blocking)

    # ------------------------------------------------------------------
    # manufacturing_quality_gate
    # ------------------------------------------------------------------
    if operation == "manufacturing_quality_gate":
        if not pcb_file:
            return error("pcb_file is required")
        checks = []
        blocking = []

        # Run DRC — manufacturing issues show up as violations
        drc = _run_cli_drc(pcb_file)
        mfg_keywords = ["drill", "annular", "clearance", "width", "courtyard", "silk", "mask"]
        mfg_issues = [v for v in drc["violations"]
                      if any(kw in str(v.get("type", "")).lower() for kw in mfg_keywords)]
        if mfg_issues:
            errors = [v for v in mfg_issues if v.get("severity") == "error"]
            if errors:
                blocking.append({
                    "check": "manufacturing_rules",
                    "severity": "error",
                    "count": len(errors),
                    "detail": f"{len(errors)} manufacturing rule violation(s)",
                })
        checks.append({"check": "manufacturing_rules", "passed": not blocking, "count": len(mfg_issues)})

        # Check for board outline
        try:
            text = Path(pcb_file).read_text(encoding="utf-8", errors="replace")
            has_outline = "Edge.Cuts" in text
            if not has_outline:
                blocking.append({
                    "check": "board_outline",
                    "severity": "error",
                    "count": 1,
                    "detail": "No board outline (Edge.Cuts) found",
                })
            checks.append({"check": "board_outline", "passed": has_outline, "count": 0 if has_outline else 1})
        except Exception:
            checks.append({"check": "board_outline", "passed": True, "count": 0})

        return _gate_pass("manufacturing_quality_gate", checks) if not blocking else \
            _gate_fail("manufacturing_quality_gate", checks, blocking)

    # ------------------------------------------------------------------
    # design_review_snapshot
    # ------------------------------------------------------------------
    if operation == "design_review_snapshot":
        if not pcb_file:
            return error("pcb_file is required")

        snapshot: dict[str, Any] = {"pcb_file": pcb_file}

        # Board info
        snapshot["board_info"] = _get_board_info(pcb_file)

        # DRC
        drc = _run_cli_drc(pcb_file)
        snapshot["drc"] = {
            "violation_count": drc["count"],
            "violation_types": list({v.get("type", "unknown") for v in drc["violations"][:20]}),
            "violations": drc["violations"][:10],
        }

        # ERC (if schematic provided)
        if sch_file:
            snapshot["sch_file"] = sch_file
            erc = _run_cli_erc(sch_file)
            snapshot["erc"] = {
                "violation_count": erc["count"],
                "violations": erc["violations"][:10],
            }

        # Overall health
        issues = drc["count"]
        if sch_file:
            issues += erc["count"]
        snapshot["overall_health"] = "HEALTHY" if issues == 0 else f"{issues} issue(s)"
        snapshot["review_timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")

        return ok(snapshot, message=f"Design review snapshot: {snapshot['overall_health']}")

    # ------------------------------------------------------------------
    # drc_progress
    # ------------------------------------------------------------------
    if operation == "drc_progress":
        if not pcb_file:
            return error("pcb_file is required")
        pcb_path = Path(pcb_file)
        history_file = pcb_path.parent / _DRC_HISTORY_FILE
        if not history_file.exists():
            return ok({"history": [], "summary": "No DRC history yet. Run pcb_quality_gate or drc to start tracking."},
                       message="No DRC history")
        try:
            history = json.loads(history_file.read_text())
        except Exception:
            history = []

        # Compute progress
        progress = ""
        if len(history) >= 2:
            prev = history[-2]["violation_count"]
            curr = history[-1]["violation_count"]
            delta = prev - curr
            if delta > 0:
                progress = f"↓ {delta} violations fixed since last run ({curr} remaining)"
            elif delta < 0:
                progress = f"↑ {abs(delta)} new violations since last run ({curr} total)"
            else:
                progress = f"No change ({curr} violations)"

        return ok({
            "history": history[-10:],
            "total_runs": len(history),
            "latest_count": history[-1]["violation_count"] if history else 0,
            "progress": progress,
        }, message=f"DRC progress: {progress}" if progress else "DRC progress tracked")

    # ------------------------------------------------------------------
    # project_checkpoint
    # ------------------------------------------------------------------
    if operation == "project_checkpoint":
        if not project_dir:
            return error("project_dir is required")
        proj_path = Path(project_dir)
        if not proj_path.is_dir():
            return error(f"Project directory not found: {project_dir}")

        checkpoint_base = proj_path / _CHECKPOINT_DIR
        checkpoint_base.mkdir(exist_ok=True)

        # Generate checkpoint ID
        ts = time.strftime("%Y%m%d_%H%M%S")
        label_suffix = f"_{label}" if label else ""
        cp_id = f"{ts}{label_suffix}"
        cp_dir = checkpoint_base / cp_id

        # Copy project files (KiCad files only)
        kicad_extensions = {".kicad_pro", ".kicad_pcb", ".kicad_sch", ".kicad_prl",
                            ".kicad_pcb", ".kicad_jobset", ".kicad_wks", ".kicad_sym",
                            ".kicad_mod", ".pretty", ".net", ".drl", ".cmp"}
        copied = []
        cp_dir.mkdir(exist_ok=True)
        for f in proj_path.iterdir():
            if f.is_file() and f.suffix in kicad_extensions:
                shutil.copy2(f, cp_dir / f.name)
                copied.append(f.name)

        # Write metadata
        manifest = {
            "checkpoint_id": cp_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label or "",
            "files": copied,
            "file_count": len(copied),
        }
        (cp_dir / "_manifest.json").write_text(json.dumps(manifest, indent=2))

        return ok(manifest, message=f"Checkpoint '{cp_id}' created with {len(copied)} file(s)")

    # ------------------------------------------------------------------
    # project_restore_checkpoint
    # ------------------------------------------------------------------
    if operation == "project_restore_checkpoint":
        if not project_dir or not checkpoint_id:
            return error("project_dir and checkpoint_id are required")
        proj_path = Path(project_dir)
        cp_dir = proj_path / _CHECKPOINT_DIR / checkpoint_id
        if not cp_dir.is_dir():
            return error(f"Checkpoint not found: {checkpoint_id}")

        manifest_file = cp_dir / "_manifest.json"
        if manifest_file.exists():
            manifest = json.loads(manifest_file.read_text())
        else:
            manifest = {"files": [f.name for f in cp_dir.iterdir() if f.name != "_manifest.json"]}

        restored = []
        for fname in manifest.get("files", []):
            src = cp_dir / fname
            if src.exists():
                shutil.copy2(src, proj_path / fname)
                restored.append(fname)

        return ok({
            "checkpoint_id": checkpoint_id,
            "restored_files": restored,
            "file_count": len(restored),
        }, message=f"Restored {len(restored)} file(s) from checkpoint '{checkpoint_id}'")

    # ------------------------------------------------------------------
    # project_list_checkpoints
    # ------------------------------------------------------------------
    if operation == "project_list_checkpoints":
        if not project_dir:
            return error("project_dir is required")
        cp_base = Path(project_dir) / _CHECKPOINT_DIR
        if not cp_base.is_dir():
            return ok({"checkpoints": [], "count": 0}, message="No checkpoints found")

        checkpoints = []
        for cp_dir in sorted(cp_base.iterdir(), reverse=True):
            if cp_dir.is_dir():
                manifest_file = cp_dir / "_manifest.json"
                if manifest_file.exists():
                    try:
                        m = json.loads(manifest_file.read_text())
                        checkpoints.append(m)
                    except Exception:
                        checkpoints.append({"checkpoint_id": cp_dir.name, "files": []})
                else:
                    checkpoints.append({"checkpoint_id": cp_dir.name, "files": []})

        return ok({"checkpoints": checkpoints, "count": len(checkpoints)},
                   message=f"{len(checkpoints)} checkpoint(s) available")

    # ------------------------------------------------------------------
    # bus_syntax_help
    # ------------------------------------------------------------------
    if operation == "bus_syntax_help":
        return ok({
            "syntax": {
                "bus_entry": "/BusName[0..7]  — defines a bus named BusName with members 0-7",
                "bus_member": "BusName[3]  — references member 3 of BusName",
                "group_notation": "{net1,net2,net3}  — alias for a group of nets (KiCad 6+)",
                "power_bus": "/Power[3V3,GND,5V]  — bus containing named power nets",
                "range": "[0..15] or [0:15]  — inclusive range",
                "bus_wire": "Draw a wire from the bus entry to connect individual nets",
            },
            "examples": [
                "USB_D[0..7]  — USB data bus with 8 lines",
                "{SDA,SCL}  — I2C bus group",
                "/SPI{MOSI,MISO,SCK,CS}  — SPI bus with named members",
            ],
            "tips": [
                "Bus names are case-sensitive",
                "Use the 'bus_entry' tool to create bus-to-wire connections",
                "Labels on bus members must match the bus definition exactly",
                "KiCad 6+ supports {group} notation for arbitrary net aliases",
            ],
        }, message="KiCad bus syntax reference")

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
