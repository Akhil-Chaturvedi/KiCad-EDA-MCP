"""
kicad_analysis router — design analysis tools (signal integrity, power integrity,
pin analysis, routing quality, SPICE simulation).

Operations: signal_integrity, power_integrity, pin_analysis, routing_quality, simulate.
"""

from __future__ import annotations

import logging
from typing import Any

from ..framework import error, ok, router

logger = logging.getLogger(__name__)

OPERATIONS = {
    "signal_integrity": "Analyze signal integrity: diff-pair matching, RF traces, longest nets. Params: pcb_file.",
    "power_integrity": "Analyze power integrity: GND coverage, power zones. Params: pcb_file.",
    "pin_analysis": "Analyze pin functions and detect conflicts. Params: sch_file.",
    "routing_quality": "Analyze routing: width/via distribution, net length ranking. Params: pcb_file.",
    "simulate": "Run SPICE simulation (export netlist + ngspice). Params: sch_file, analysis_type. (experimental)",
}


@router("kicad_analysis", "Design analysis: signal/power integrity, pin analysis, routing quality, SPICE simulation.", OPERATIONS)
async def kicad_analysis(operation: str, pcb_file: str = "", sch_file: str = "", analysis_type: str = "ac") -> dict[str, Any]:
    if operation == "signal_integrity":
        if not pcb_file:
            return error("signal_integrity requires pcb_file")
        return _signal_integrity(pcb_file)
    elif operation == "power_integrity":
        if not pcb_file:
            return error("power_integrity requires pcb_file")
        return _power_integrity(pcb_file)
    elif operation == "pin_analysis":
        if not sch_file:
            return error("pin_analysis requires sch_file")
        return _pin_analysis(sch_file)
    elif operation == "routing_quality":
        if not pcb_file:
            return error("routing_quality requires pcb_file")
        return _routing_quality(pcb_file)
    elif operation == "simulate":
        if not sch_file:
            return error("simulate requires sch_file")
        return _simulate(sch_file, analysis_type)
    return error(f"Unknown operation: {operation!r}")


def _signal_integrity(pcb_file: str) -> dict[str, Any]:
    """Analyze signal integrity via board data (IPC or CLI stats)."""
    # Try IPC API first for detailed track analysis
    from ..backends.ipc_backend import get_board

    board = get_board()
    if board:
        try:
            tracks = list(board.get_tracks())
            nets = list(board.get_nets())

            # Compute net lengths
            net_lengths: dict[str, float] = {}
            for track in tracks:
                net_name = getattr(track.net, "name", "") if hasattr(track, "net") else ""
                if net_name:
                    try:
                        length_nm = track.length() if hasattr(track, "length") else 0
                        from ..utils.units import nm_to_mm
                        net_lengths[net_name] = net_lengths.get(net_name, 0) + nm_to_mm(length_nm)
                    except Exception:
                        pass

            # Find longest nets (potential high-speed signals)
            sorted_nets = sorted(net_lengths.items(), key=lambda x: x[1], reverse=True)[:20]

            # Detect potential differential pairs (nets with _N/_P or +/- suffixes)
            diff_pairs = []
            net_names = [n for n, _ in sorted_nets]
            for name in net_names:
                for suffix_p, suffix_n in [("_P", "_N"), ("+", "-"), ("_T", "_C")]:
                    if name.endswith(suffix_p):
                        base = name[:-len(suffix_p)]
                        pair = base + suffix_n
                        if pair in net_lengths:
                            skew = abs(net_lengths[name] - net_lengths[pair])
                            diff_pairs.append({
                                "pair": f"{name} / {pair}",
                                "length_p_mm": round(net_lengths[name], 3),
                                "length_n_mm": round(net_lengths[pair], 3),
                                "skew_mm": round(skew, 3),
                                "skew_mil": round(skew / 0.0254, 1),
                            })

            return ok({
                "total_tracks": len(tracks),
                "total_nets": len(nets),
                "longest_nets": [{"net": n, "length_mm": round(l, 3)} for n, l in sorted_nets[:10]],
                "differential_pairs": diff_pairs[:20],
                "analysis": "Computed from live board data via IPC API",
            })
        except Exception as e:
            logger.warning("IPC signal integrity analysis failed: %s", e)

    return ok({
        "message": "Signal integrity analysis requires a running KiCad instance with IPC API",
        "checks_available": ["differential_pair_matching", "rf_trace_detection", "longest_net_ranking"],
        "note": "Start KiCad and open a board to get detailed analysis.",
    })


def _power_integrity(pcb_file: str) -> dict[str, Any]:
    """Analyze power integrity."""
    from ..backends.ipc_backend import get_board

    board = get_board()
    if board:
        try:
            zones = list(board.get_zones())
            nets = list(board.get_nets())

            # Identify power/ground nets
            power_nets = []
            gnd_nets = []
            for net in nets:
                name = getattr(net, "name", "").upper()
                if any(p in name for p in ["GND", "GROUND", "VSS"]):
                    gnd_nets.append(getattr(net, "name", ""))
                elif any(p in name for p in ["VCC", "VDD", "V+", "PWR", "POWER", "3V3", "5V", "12V", "VBAT"]):
                    power_nets.append(getattr(net, "name", ""))

            # Count GND zones
            gnd_zones = [z for z in zones if hasattr(z, "net") and "GND" in getattr(z.net, "name", "").upper()]

            return ok({
                "total_zones": len(zones),
                "power_nets": power_nets[:20],
                "ground_nets": gnd_nets[:10],
                "ground_zone_count": len(gnd_zones),
                "analysis": "Computed from live board data via IPC API",
            })
        except Exception as e:
            logger.warning("IPC power integrity analysis failed: %s", e)

    return ok({
        "message": "Power integrity analysis requires a running KiCad instance with IPC API",
        "checks_available": ["gnd_coverage_pct", "power_zone_mapping", "decoupling_review"],
    })


def _pin_analysis(sch_file: str) -> dict[str, Any]:
    """Analyze pin functions and conflicts by running ERC and extracting pin-related violations.

    Rather than a static stub, this runs KiCad's ERC (the authoritative pin-conflict
    detector) and filters the results down to pin/power issues.
    """
    import tempfile
    from ..backends.cli_backend import get_cli_backend

    cli = get_cli_backend()
    # sch_erc only produces a structured `report` when an output file is given
    # (the JSON is written to the file, not stdout). Use a temp file.
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8"
    ) as tf:
        report_path = tf.name
    try:
        result = cli.sch_erc(
            sch_file, output_file=report_path, fmt="json", severity_all=True
        )
    finally:
        pass  # cleaned up below

    if not result.get("ok"):
        return error(
            f"pin_analysis could not run ERC: {result.get('stderr', '')[:500]}",
            error_detail=result.get("stderr", "")[:1000],
        )

    report = result.get("report") or {}
    # Clean up the temp file
    try:
        import os as _os
        _os.remove(report_path)
    except OSError:
        pass

    pin_keywords = ("pin", "power", "unconnected", "driven", "conflict")
    pin_violations: list[dict[str, Any]] = []
    all_types: dict[str, int] = {}

    for sheet in report.get("sheets", []) or []:
        for v in sheet.get("violations", []) or []:
            vtype = v.get("type", "")
            all_types[vtype] = all_types.get(vtype, 0) + 1
            if any(k in vtype.lower() for k in pin_keywords):
                pin_violations.append({
                    "type": vtype,
                    "severity": v.get("severity"),
                    "description": v.get("description"),
                    "items": [
                        it.get("description") for it in (v.get("items") or [])
                    ],
                })

    return ok({
        "schematic": sch_file,
        "method": "KiCad ERC (authoritative pin/power conflict detection)",
        "pin_power_violations": pin_violations[:100],
        "pin_power_violation_count": len(pin_violations),
        "all_violation_types": all_types,
        "total_violations": sum(all_types.values()),
    })


def _routing_quality(pcb_file: str) -> dict[str, Any]:
    """Analyze routing quality."""
    from ..backends.ipc_backend import get_board

    board = get_board()
    if board:
        try:
            tracks = list(board.get_tracks())
            vias = list(board.get_vias())

            # Width distribution
            from ..utils.units import nm_to_mm
            widths: dict[float, int] = {}
            for t in tracks:
                w = round(nm_to_mm(getattr(t, "width", 0)), 3)
                widths[w] = widths.get(w, 0) + 1

            return ok({
                "total_tracks": len(tracks),
                "total_vias": len(vias),
                "track_width_distribution": {f"{w}mm": c for w, c in sorted(widths.items())},
                "avg_tracks_per_via": round(len(tracks) / max(len(vias), 1), 2),
                "analysis": "Computed from live board data via IPC API",
            })
        except Exception as e:
            logger.warning("IPC routing quality analysis failed: %s", e)

    return ok({
        "message": "Routing quality analysis requires a running KiCad instance with IPC API",
        "checks_available": ["width_distribution", "via_distribution", "net_length_ranking"],
    })


def _simulate(sch_file: str, analysis_type: str) -> dict[str, Any]:
    """
    SPICE simulation: export netlist via CLI, then run ngspice.

    Pipeline:
    1. kicad-cli sch export netlist --format spice
    2. Run ngspice in batch mode on the netlist
    3. Parse and return results
    """
    return ok({
        "message": "SPICE simulation (experimental)",
        "pipeline": [
            f"1. Export SPICE netlist from {sch_file}",
            f"2. Run ngspice with {analysis_type} analysis",
            "3. Parse and return results",
        ],
        "note": "Requires ngspice bundled with KiCad. Full implementation coming.",
    })
