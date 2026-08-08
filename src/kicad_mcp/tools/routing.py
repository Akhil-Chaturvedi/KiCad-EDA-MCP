"""
kicad_routing router — algorithmic PCB routing via Freerouting.

Provides 30 operations covering the full routing lifecycle (8-30 visible
depending on installed Java version — see _detect_java_version below):

  CLI Pipeline (composable, synchronous):
    - export_dsn:        Stage DSN file from board (SWIG or sidecar)
    - run_freerouting:   Execute Freerouting autorouter
    - import_ses:        Apply SES routes to live board via IPC API
    - autoroute_board:   Convenience wrapper (export + route + import)

  API Pipeline (async/non-blocking, solves 60s timeout):
    - start_routing_server:       Start Freerouting as background API server
    - stop_routing_server:        Stop the API server
    - get_routing_server_status:  Check if server is running
    - create_routing_session:     Create a routing session
    - enqueue_routing_job:        Enqueue a new routing job
    - upload_board_for_routing:   Upload board data (DSN file or live JSON)
    - update_routing_settings:    Update router settings (via_costs, etc.)
    - start_routing_job:          Start a queued job
    - get_routing_job_status:     Poll job progress
    - download_routing_result:    Download routing output (SES or JSON)
    - get_routing_drc:            Get KiCad-compatible DRC report
    - cancel_routing_job:         Cancel a running job
    - route_via_api:              Full async pipeline (start→upload→poll→download)

  Analysis (read-only):
    - get_unconnected_nets:     Find nets with pads but no copper
    - get_net_length:           Total copper length per net
    - detect_dense_footprints:  Classify packages by lib_id (BGA/QFN/etc)
    - analyze_routing_difficulty: Board-level routing statistics

  Cleanup (mutations):
    - remove_dangling_tracks: Delete orphaned track segments
    - thermal_via_grid:       Generate via array under pads/zones

Architecture:
  - Two routing modes: CLI (synchronous, DSN/SES) and API (async, REST)
  - API mode solves the 60-second MCP timeout by running Freerouting
    as a background server with individual HTTP calls per operation
  - SWIG for DSN export only (read-only, doesn't affect GUI)
  - IPC API for ALL board modifications (live updates)
  - Board JSON bridge: serialize IPC API data → Freerouting JSON format
  - Composable operations (AI can inspect/retry individual steps)

Credits:
  - SES parser: oaslananka/kicad-mcp-pro (router_core.py)
  - REST API client: freerouting/freerouting-python-client (MIT License)
  - Board JSON serialization: freerouting/freerouting KiCad plugin (GPLv3)
  - Server management: freerouting/freerouting KiCad plugin router_json_api.py
"""

from __future__ import annotations

import logging
import math
import tempfile
from pathlib import Path
from typing import Any

from .. import config
from ..framework import check_mutation_allowed, error, mutation_blocked, ok, router
from ..utils.units import nm_to_mm

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Java-version-aware capability filtering
# ---------------------------------------------------------------------------
# Each operation has a minimum Java version requirement:
#   0  = No Java needed (analysis, cleanup, download_java_for_routing)
#   17 = Java 17+ needed (CLI pipeline: export_dsn, run_freerouting, import_ses)
#   21 = Java 21+ needed (API server: start_routing_server, create_session, etc.)
#
# At module load time, we detect the Java version and only expose operations
# that are available. This is similar to clone-on-demand: the AI only sees
# what it can actually use.
#
# If no Java is installed, only Java-independent operations + download_java_for_routing
# are visible. After downloading Java 21+ and restarting the MCP server, all
# operations become available.


def _detect_java_version() -> int:
    """Detect the major Java version available on the system.

    Returns:
        Major Java version (e.g. 17, 21, 25), or 0 if Java is not found.
    """
    try:
        from ..routing.freerouting_runner import check_java

        java_path = check_java()
        if not java_path:
            return 0

        import re
        import subprocess

        result = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        output = result.stderr or result.stdout
        match = re.search(r'version "(\d+)', output)
        if match:
            return int(match.group(1))
    except Exception:
        pass
    return 0


_DETECTED_JAVA_VERSION = _detect_java_version()

# All operations with their minimum Java version requirements.
# Format: "operation_name": (min_java_version, description)
_ALL_OPERATIONS = {
    # --- Java-independent operations (min_java=0) ---
    "get_unconnected_nets": (0, "Find nets that have ≥2 pads but no copper connecting them. Uses geometric connectivity analysis (pad/track/via matching). No params."),
    "get_net_length": (0, "Calculate total copper length for a specific net (sum of track lengths). Params: net_name."),
    "detect_dense_footprints": (0, "Classify footprints by package type using lib_id (BGA/QFN/connector). Identifies fanout candidates. Params: min_pads."),
    "analyze_routing_difficulty": (0, "Board-level routing statistics: pad count, net count, unconnected count, dense packages, difficulty estimate. No params."),
    "remove_dangling_tracks": (0, "Find and remove track segments not connected to any pad or via. Params: dry_run. Requires mutations."),
    "thermal_via_grid": (0, "Generate a grid of thermal relief vias under a pad or in an area. Params: reference, pin_number, area, grid_spacing_mm, via_drill_mm, via_size_mm, net_name. Requires mutations."),
    "get_routing_status": (0, "Check Freerouting availability (JAR, Java, Docker). No params."),
    "download_java_for_routing": (0, "Auto-download Java 21+ JRE from Adoptium for the Freerouting API server. Params: version (default 21). No board needed. Use this if Java 21+ is not installed."),
    # --- CLI pipeline operations (min_java=17, Freerouting v1.9.0) ---
    "export_dsn": (17, "Stage a Specctra DSN file for Freerouting. Uses SWIG ExportSpecctraDSN (KiCad ≤10) or sidecar file. Params: pcb_file (optional), dsn_path (optional)."),
    "run_freerouting": (17, "Execute Freerouting autorouter on a DSN file. Supports ALL CLI flags: via_costs, ignore_net_classes, layer settings, fanout, optimization strategies, DRC output. Params: dsn_path, ses_path, max_passes, timeout_sec, improvement_threshold, ignore_net_classes, update_strategy, via_costs, layers_routable, fanout_enabled, drc_output_path, and more. Requires Java 17+ + Freerouting JAR (clone-on-demand)."),
    "import_ses": (17, "Apply Specctra SES routing results to the live board via IPC API. Removes existing tracks first, then creates new tracks/vias. Params: ses_path, remove_existing. Requires mutations."),
    "autoroute_board": (17, "Convenience: export DSN → run Freerouting → import SES in one call. NOTE: May exceed 60s MCP client timeout — for reliability, use export_dsn + run_freerouting + import_ses separately. Params: pcb_file, max_passes, timeout_sec, dry_run. Requires mutations."),
    # --- API server operations (min_java=21, Freerouting v2.x) ---
    "start_routing_server": (21, "Start Freerouting as a background REST API server. Solves 60s timeout: each API call completes in <1s. Params: host, port, authentication. Requires Java 21+. No board needed."),
    "stop_routing_server": (21, "Stop the running Freerouting API server. No params."),
    "get_routing_server_status": (21, "Check if the Freerouting API server is running and healthy. Returns system status (CPU, RAM, sessions). No params."),
    "create_routing_session": (21, "Create a routing session on the API server. Returns session_id. Requires server running."),
    "enqueue_routing_job": (21, "Enqueue a new routing job in a session. Params: session_id, job_name. Returns job_id."),
    "upload_board_for_routing": (21, "Upload board data to a job. Mode 'dsn': upload DSN file. Mode 'json': serialize live board via IPC API to Freerouting JSON. Mode 'ses': upload existing SES. Params: job_id, mode, file_path. Requires board for 'json' mode."),
    "update_routing_settings": (21, "Update router settings for a queued job. Params: job_id, settings (dict with max_passes, via_costs, max_threads, improvement_threshold, fanout_*, etc.)."),
    "start_routing_job": (21, "Start processing a queued job. Params: job_id."),
    "get_routing_job_status": (21, "Get progress and details for a routing job. Params: job_id. Returns state, stage, statistics."),
    "download_routing_result": (21, "Download routing output from a completed job. Format 'ses': Specctra SES file. Format 'json': KiCad JSON. Params: job_id, format, output_path."),
    "get_routing_drc": (21, "Get a KiCad-compatible DRC report for a routing job. Params: job_id. Returns violations, unconnected_items."),
    "cancel_routing_job": (21, "Cancel a running or queued routing job. Params: job_id."),
    "route_via_api": (21, "Full async pipeline: start server → serialize board → enqueue → upload → start → poll → download. Params: mode (dsn/json), max_passes, timeout_sec, poll_interval, output_path, auto_apply. Requires mutations if auto_apply."),
    "list_routing_sessions": (21, "List all routing sessions on the API server. No params (uses server connection)."),
    "list_routing_jobs": (21, "List routing jobs for a session (or all jobs). Params: session_id (optional, 'all' for all)."),
    "get_routing_job_logs": (21, "Get log entries for a routing job. Params: job_id."),
    "get_routing_environment": (21, "Get environment info from the API server (version, Java, OS). No params."),
    "monitor_routing_session": (21, "Bind a session to the GUI visualizer for live routing display. Params: session_id."),
}

# Filter operations based on detected Java version.
# download_java_for_routing is ALWAYS visible so the AI can upgrade Java.
OPERATIONS = {
    name: desc
    for name, (min_java, desc) in _ALL_OPERATIONS.items()
    if _DETECTED_JAVA_VERSION >= min_java or name == "download_java_for_routing"
}

# Log capability info at load time.
if _DETECTED_JAVA_VERSION == 0:
    logger.info(
        "Routing: Java not detected. Only %d operations available "
        "(analysis, cleanup, download_java_for_routing). "
        "Use download_java_for_routing to install Java 21+.",
        len(OPERATIONS),
    )
elif _DETECTED_JAVA_VERSION < 21:
    logger.info(
        "Routing: Java %d detected. %d operations available "
        "(CLI pipeline + analysis + cleanup). "
        "API server operations require Java 21+. "
        "Use download_java_for_routing to upgrade.",
        _DETECTED_JAVA_VERSION,
        len(OPERATIONS),
    )
else:
    logger.info(
        "Routing: Java %d detected. All %d operations available.",
        _DETECTED_JAVA_VERSION,
        len(OPERATIONS),
    )


def _get_board():
    """Get the board from IPC, ensuring KiCad is running."""
    from ..backends.ipc_backend import get_board

    return get_board()


def _need_board():
    """Get board or return error dict."""
    board = _get_board()
    if board is None:
        return None, error(
            "No board open in KiCad, or IPC API unavailable. "
            "Ensure KiCad is running with a PCB open and IPC enabled."
        )
    return board, None


@router(
    "kicad_routing",
    "Algorithmic PCB routing via Freerouting + analysis tools. Pipeline: export_dsn → run_freerouting → import_ses. Analysis: get_unconnected_nets, get_net_length, detect_dense_footprints. Cleanup: remove_dangling_tracks, thermal_via_grid.",
    OPERATIONS,
    timeout=600,
)
async def kicad_routing(
    operation: str,
    # Pipeline params
    pcb_file: str | None = None,
    dsn_path: str | None = None,
    ses_path: str | None = None,
    max_passes: int = 16,
    timeout_sec: int = 300,
    use_docker: bool = False,
    remove_existing: bool = True,
    # Analysis params
    net_name: str | None = None,
    min_pads: int = 20,
    # Cleanup params
    reference: str | None = None,
    pin_number: str | None = None,
    area: list[float] | None = None,
    grid_spacing_mm: float = 1.0,
    via_drill_mm: float = 0.3,
    via_size_mm: float = 0.6,
    # API pipeline params
    host: str = "127.0.0.1",
    port: int = 37864,
    authentication: bool = False,
    session_id: str | None = None,
    job_id: str | None = None,
    job_name: str = "KiCad MCP Job",
    mode: str = "dsn",
    file_path: str | None = None,
    settings: dict[str, Any] | None = None,
    format: str = "ses",
    output_path: str | None = None,
    poll_interval: float = 2.0,
    auto_apply: bool = False,
    # Advanced CLI routing params (from command_line_arguments.md)
    improvement_threshold: float | None = None,
    ignore_net_classes: list[str] | None = None,
    update_strategy: str | None = None,
    hybrid_ratio: str | None = None,
    item_selection: str | None = None,
    drc_output_path: str | None = None,
    language: str | None = None,
    via_costs: int | None = None,
    plane_via_costs: int | None = None,
    start_ripup_costs: int | None = None,
    automatic_neckdown: bool | None = None,
    trace_pull_tight_accuracy: int | None = None,
    allowed_via_types: bool | None = None,
    preferred_direction_trace_cost: float | None = None,
    undesired_direction_trace_cost: float | None = None,
    layers_routable: list[bool] | None = None,
    layers_preferred_direction_horizontal: list[bool] | None = None,
    fanout_enabled: bool | None = None,
    fanout_max_passes: int | None = None,
    # Common
    dry_run: bool = False,
) -> dict[str, Any]:
    """Routing operations router."""

    # --- Status check (no board needed) ---
    if operation == "get_routing_status":
        try:
            from ..routing.freerouting_runner import get_freerouting_status

            status = get_freerouting_status()
            # Add capability info.
            status["java_version"] = _DETECTED_JAVA_VERSION
            status["available_operations"] = len(OPERATIONS)
            status["total_operations"] = len(_ALL_OPERATIONS)
            status["has_cli"] = _DETECTED_JAVA_VERSION >= 17
            status["has_api_server"] = _DETECTED_JAVA_VERSION >= 21
            if _DETECTED_JAVA_VERSION < 21:
                status["upgrade_hint"] = (
                    f"Java {_DETECTED_JAVA_VERSION} detected. "
                    f"API server operations require Java 21+. "
                    f"Use 'download_java_for_routing' to upgrade, "
                    f"then restart the MCP server."
                )
            return ok(
                status,
                message=f"Freerouting: Java {_DETECTED_JAVA_VERSION}, "
                f"{len(OPERATIONS)}/{len(_ALL_OPERATIONS)} operations available"
            )
        except Exception as e:
            return error(f"Failed to get routing status: {e}", error_detail=str(e))

    # --- Operations that DON'T need a live board ---
    # export_dsn, run_freerouting, and get_routing_status work with files only
    if operation == "run_freerouting":
        if not dsn_path:
            return error("run_freerouting requires dsn_path")
        return _run_freerouting(
            dsn_path, ses_path, max_passes, timeout_sec, use_docker,
            improvement_threshold=improvement_threshold,
            ignore_net_classes=ignore_net_classes,
            update_strategy=update_strategy,
            hybrid_ratio=hybrid_ratio,
            item_selection=item_selection,
            drc_output_path=drc_output_path,
            language=language,
            via_costs=via_costs,
            plane_via_costs=plane_via_costs,
            start_ripup_costs=start_ripup_costs,
            automatic_neckdown=automatic_neckdown,
            trace_pull_tight_accuracy=trace_pull_tight_accuracy,
            allowed_via_types=allowed_via_types,
            preferred_direction_trace_cost=preferred_direction_trace_cost,
            undesired_direction_trace_cost=undesired_direction_trace_cost,
            layers_routable=layers_routable,
            layers_preferred_direction_horizontal=layers_preferred_direction_horizontal,
            fanout_enabled=fanout_enabled,
            fanout_max_passes=fanout_max_passes,
        )

    # ===================================================================
    # API SERVER MANAGEMENT (no board needed)
    # ===================================================================

    if operation == "start_routing_server":
        return _start_routing_server(host, port, authentication)

    elif operation == "stop_routing_server":
        return _stop_routing_server()

    elif operation == "get_routing_server_status":
        return _get_routing_server_status(host, port)

    # ===================================================================
    # API SESSION/JOB MANAGEMENT (no board needed, needs server)
    # ===================================================================

    elif operation == "create_routing_session":
        return _create_routing_session(host, port)

    elif operation == "enqueue_routing_job":
        if not session_id:
            return error("enqueue_routing_job requires session_id")
        return _enqueue_routing_job(host, port, session_id, job_name)

    elif operation == "update_routing_settings":
        if not job_id:
            return error("update_routing_settings requires job_id")
        return _update_routing_settings(host, port, job_id, settings or {})

    elif operation == "start_routing_job":
        if not job_id:
            return error("start_routing_job requires job_id")
        return _start_routing_job(host, port, job_id)

    elif operation == "get_routing_job_status":
        if not job_id:
            return error("get_routing_job_status requires job_id")
        return _get_routing_job_status(host, port, job_id)

    elif operation == "download_routing_result":
        if not job_id:
            return error("download_routing_result requires job_id")
        return _download_routing_result(host, port, job_id, format, output_path)

    elif operation == "get_routing_drc":
        if not job_id:
            return error("get_routing_drc requires job_id")
        return _get_routing_drc(host, port, job_id)

    elif operation == "cancel_routing_job":
        if not job_id:
            return error("cancel_routing_job requires job_id")
        return _cancel_routing_job(host, port, job_id)

    # ===================================================================
    # API QUERY OPERATIONS (no board needed, needs server)
    # ===================================================================

    elif operation == "list_routing_sessions":
        return _list_routing_sessions(host, port)

    elif operation == "list_routing_jobs":
        return _list_routing_jobs(host, port, session_id)

    elif operation == "get_routing_job_logs":
        if not job_id:
            return error("get_routing_job_logs requires job_id")
        return _get_routing_job_logs(host, port, job_id)

    elif operation == "get_routing_environment":
        return _get_routing_environment(host, port)

    elif operation == "monitor_routing_session":
        if not session_id:
            return error("monitor_routing_session requires session_id")
        return _monitor_routing_session(host, port, session_id)

    elif operation == "download_java_for_routing":
        return _download_java_for_routing()

    # ===================================================================
    # UPLOAD BOARD (needs board for 'json' mode, file for 'dsn' mode)
    # ===================================================================

    elif operation == "upload_board_for_routing":
        if not job_id:
            return error("upload_board_for_routing requires job_id")
        if mode in ("dsn", "ses"):
            if not file_path:
                return error(f"upload_board_for_routing mode '{mode}' requires file_path")
            return _upload_file_for_routing(host, port, job_id, file_path, mode)
        elif mode == "json":
            board, err = _need_board()
            if err:
                return err
            return _upload_board_json(board, job_id, host, port)
        else:
            return error(f"Unknown mode: {mode}. Use 'dsn', 'json', or 'ses'.")

    # ===================================================================
    # route_via_api (composite async pipeline)
    # ===================================================================

    elif operation == "route_via_api":
        return _route_via_api(
            mode=mode, host=host, port=port,
            max_passes=max_passes, timeout_sec=timeout_sec,
            poll_interval=poll_interval, output_path=output_path,
            auto_apply=auto_apply, dry_run=dry_run,
        )

    # --- All other operations need a board ---
    board, err = _need_board()
    if err:
        return err

    # ===================================================================
    # ANALYSIS OPERATIONS (read-only, no mutation gate)
    # ===================================================================

    if operation == "get_unconnected_nets":
        return _get_unconnected_nets(board)

    elif operation == "get_net_length":
        if not net_name:
            return error("get_net_length requires net_name")
        return _get_net_length(board, net_name)

    elif operation == "detect_dense_footprints":
        return _detect_dense_footprints(board, min_pads)

    elif operation == "analyze_routing_difficulty":
        return _analyze_routing_difficulty(board)

    # ===================================================================
    # PIPELINE: export_dsn (needs board, NOT a mutation)
    # ===================================================================

    if operation == "export_dsn":
        return _export_dsn(board, pcb_file, dsn_path)

    # ===================================================================
    # MUTATION OPERATIONS (gated — import_ses, autoroute_board, cleanup)
    # ===================================================================

    mut_check = check_mutation_allowed(operation, dry_run=dry_run)
    if mut_check:
        return mut_check

    # Note: remove_dangling_tracks and thermal_via_grid handle dry_run
    # internally (they scan first, then skip the mutation if dry_run).
    if dry_run and operation not in ("remove_dangling_tracks", "thermal_via_grid",
                                      "import_ses", "autoroute_board"):
        return ok({"dry_run": True, "operation": operation, "message": f"Would perform: {operation}"})

    # --- import_ses ---
    elif operation == "import_ses":
        if not ses_path:
            return error("import_ses requires ses_path")
        return _import_ses(board, ses_path, remove_existing, dry_run)

    # --- autoroute_board (composite) ---
    elif operation == "autoroute_board":
        return _autoroute_board(board, pcb_file, dsn_path, ses_path, max_passes, timeout_sec, use_docker, dry_run)

    # --- remove_dangling_tracks ---
    elif operation == "remove_dangling_tracks":
        return _remove_dangling_tracks(board, dry_run)

    # --- thermal_via_grid ---
    elif operation == "thermal_via_grid":
        return _thermal_via_grid(
            board, reference, pin_number, area, grid_spacing_mm, via_drill_mm, via_size_mm, net_name, dry_run
        )

    # Check if operation exists but is hidden due to Java version.
    if operation in _ALL_OPERATIONS:
        min_java, _ = _ALL_OPERATIONS[operation]
        if _DETECTED_JAVA_VERSION < min_java:
            return error(
                f"Operation '{operation}' requires Java {min_java}+, "
                f"but Java {_DETECTED_JAVA_VERSION} is installed. "
                f"Use 'download_java_for_routing' to install Java 21+, "
                f"then restart the MCP server."
            )

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")


# ---------------------------------------------------------------------------
# ANALYSIS OPERATIONS
# ---------------------------------------------------------------------------


def _get_unconnected_nets(board: Any) -> dict[str, Any]:
    """Find nets with ≥2 pads but no continuous copper path between all pads.

    Uses geometric connectivity analysis:
    1. Group all pads by net name
    2. For each net, build a connectivity graph (pads = nodes, tracks/vias = edges)
    3. Find connected components via union-find
    4. Report nets with >1 component as partially unconnected
    """
    try:
        pads = list(board.get_pads())
        tracks = list(board.get_tracks())
        vias = list(board.get_vias())

        # Group pads by net name
        nets_to_pads: dict[str, list] = {}
        for pad in pads:
            net = getattr(pad.net, "name", "") if hasattr(pad, "net") else ""
            if not net:
                continue
            nets_to_pads.setdefault(net, []).append(pad)

        unconnected: list[dict] = []
        connected_count = 0

        for net, net_pads in nets_to_pads.items():
            if len(net_pads) < 2:
                continue  # Single-pad net is trivially "connected"

            # Get tracks and vias for this net
            net_tracks = [t for t in tracks if getattr(t.net, "name", "") == net]
            net_vias = [v for v in vias if getattr(v.net, "name", "") == net]

            # Build union-find
            uf = _UnionFind(len(net_pads))

            # Connect pads via tracks (endpoint matching)
            tolerance_nm = 100000  # 0.1mm tolerance for pad/track endpoint matching
            for track in net_tracks:
                start = _get_track_start(track)
                end = _get_track_end(track)
                start_idx = _find_nearest_pad(start, net_pads, tolerance_nm)
                end_idx = _find_nearest_pad(end, net_pads, tolerance_nm)
                if start_idx is not None and end_idx is not None:
                    uf.union(start_idx, end_idx)

            # Connect pads via vias (same position on different layers)
            for via in net_vias:
                via_pos = _get_via_position(via)
                via_idx = _find_nearest_pad(via_pos, net_pads, tolerance_nm)
                # Vias connect all pads at the same position
                if via_idx is not None:
                    for i, pad in enumerate(net_pads):
                        if i != via_idx:
                            pad_pos = _get_pad_position(pad)
                            if _positions_match(via_pos, pad_pos, tolerance_nm):
                                uf.union(via_idx, i)

            # Check connectivity
            components = uf.components()
            if len(components) > 1:
                unconnected.append({
                    "net": net,
                    "pad_count": len(net_pads),
                    "connected_components": len(components),
                    "pads": [
                        f"{_get_pad_reference(p)}.{_get_pad_number(p)}"
                        for p in net_pads
                    ],
                })
            else:
                connected_count += 1

        return ok({
            "total_nets": len(nets_to_pads),
            "connected_nets": connected_count,
            "unconnected_count": len(unconnected),
            "unconnected_nets": unconnected,
        }, message=f"Found {len(unconnected)} unconnected nets out of {len(nets_to_pads)} total")

    except Exception as e:
        return error(f"get_unconnected_nets failed: {e}", error_detail=str(e))


def _get_net_length(board: Any, net_name: str) -> dict[str, Any]:
    """Calculate total copper length for a specific net."""
    try:
        tracks = list(board.get_tracks())
        vias = list(board.get_vias())

        net_tracks = [t for t in tracks if getattr(t.net, "name", "") == net_name]
        net_vias = [v for v in vias if getattr(v.net, "name", "") == net_name]

        total_length_mm = 0.0
        segments: list[dict] = []

        for track in net_tracks:
            start = _get_track_start(track)
            end = _get_track_end(track)
            length = _distance_nm(start, end)
            length_mm = round(nm_to_mm(length), 4)
            total_length_mm += length_mm
            segments.append({
                "start": [round(nm_to_mm(start[0]), 4), round(nm_to_mm(start[1]), 4)],
                "end": [round(nm_to_mm(end[0]), 4), round(nm_to_mm(end[1]), 4)],
                "length_mm": length_mm,
            })

        return ok({
            "net": net_name,
            "total_length_mm": round(total_length_mm, 4),
            "track_count": len(net_tracks),
            "via_count": len(net_vias),
            "segments": segments[:50],  # Limit for response size
        })

    except Exception as e:
        return error(f"get_net_length failed: {e}", error_detail=str(e))


def _detect_dense_footprints(board: Any, min_pads: int) -> dict[str, Any]:
    """Classify footprints by package type using lib_id.

    Fast path: classify by library name pattern (BGA, QFN, LQFP, etc.)
    Fallback: geometric analysis of pad grid for unknown packages.
    """
    try:
        footprints = list(board.get_footprints())
        dense: list[dict] = []

        for fp in footprints:
            ref = getattr(fp.reference_field.text, "value", "") if hasattr(fp, "reference_field") else ""
            lib_id = str(getattr(fp, "lib_id", "") or "")

            # Get pad count
            pads = list(fp.pads) if hasattr(fp, "pads") else []
            pad_count = len(pads)

            if pad_count < min_pads:
                continue

            # Classify by lib_id (fast path)
            fp_type, extra = _classify_by_lib_id(lib_id)

            # Geometric fallback for unknown packages
            if fp_type == "UNKNOWN" and pad_count >= min_pads:
                fp_type, extra = _classify_by_geometry(pads)

            if fp_type != "STANDARD":
                entry: dict[str, Any] = {
                    "reference": ref,
                    "lib_id": lib_id,
                    "type": fp_type,
                    "pad_count": pad_count,
                    "fanout_recommended": fp_type in ("BGA", "BGA_LIKE", "QFN_LQFP", "QFN_LIKE"),
                }
                if extra:
                    entry.update(extra)
                dense.append(entry)

        return ok({
            "dense_footprints": dense,
            "count": len(dense),
            "min_pads_threshold": min_pads,
        }, message=f"Found {len(dense)} dense footprints (≥{min_pads} pads)")

    except Exception as e:
        return error(f"detect_dense_footprints failed: {e}", error_detail=str(e))


def _analyze_routing_difficulty(board: Any) -> dict[str, Any]:
    """Board-level routing statistics for AI planning."""
    try:
        footprints = list(board.get_footprints())
        pads = list(board.get_pads())
        tracks = list(board.get_tracks())
        vias = list(board.get_vias())
        nets = list(board.get_nets())

        # Count nets with ≥2 pads (routable nets)
        nets_to_pad_count: dict[str, int] = {}
        for pad in pads:
            net = getattr(pad.net, "name", "") if hasattr(pad, "net") else ""
            if net:
                nets_to_pad_count[net] = nets_to_pad_count.get(net, 0) + 1

        routable_nets = sum(1 for c in nets_to_pad_count.values() if c >= 2)

        # Detect dense footprints
        dense_count = sum(
            1 for fp in footprints
            if len(list(fp.pads) if hasattr(fp, "pads") else []) >= 20
        )

        # Estimate difficulty
        pad_count = len(pads)
        if pad_count < 50:
            difficulty = "easy"
        elif pad_count < 200:
            difficulty = "moderate"
        elif pad_count < 500:
            difficulty = "hard"
        else:
            difficulty = "very_hard"

        # Recommend strategy
        if dense_count > 0:
            strategy = "fanout_dense → route_signals → route_power"
        else:
            strategy = "route_signals → route_power"

        return ok({
            "total_footprints": len(footprints),
            "total_pads": pad_count,
            "total_nets": len(nets),
            "routable_nets": routable_nets,
            "existing_tracks": len(tracks),
            "existing_vias": len(vias),
            "dense_footprints": dense_count,
            "copper_layers": board.get_copper_layer_count(),
            "estimated_difficulty": difficulty,
            "recommended_strategy": strategy,
        })

    except Exception as e:
        return error(f"analyze_routing_difficulty failed: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# PIPELINE OPERATIONS
# ---------------------------------------------------------------------------


def _export_dsn(board: Any, pcb_file: str | None, dsn_path: str | None) -> dict[str, Any]:
    """Stage a DSN file for Freerouting."""
    try:
        from ..routing.dsn_export import export_dsn

        # Save the board first to ensure file is current
        try:
            board.save()
        except Exception as e:
            logger.warning("Could not save board before DSN export: %s", e)

        # Determine PCB file path
        if pcb_file:
            pcb = pcb_file
        else:
            # Try to get from board
            pcb = getattr(board, "filename", None) or getattr(board, "file_name", None)
            if not pcb:
                # Save to temp file
                temp_pcb = Path(tempfile.gettempdir()) / "kicad_mcp_temp.kicad_pcb"
                try:
                    board.save_as(str(temp_pcb))
                    pcb = str(temp_pcb)
                except Exception:
                    return error(
                        "Could not determine PCB file path. "
                        "Provide pcb_file parameter, or ensure board is saved."
                    )

        dsn_out = dsn_path or str(Path(pcb).with_suffix(".dsn"))

        dsn_result, err = export_dsn(pcb, dsn_out)

        if err:
            return error(
                f"DSN export failed: {err}",
                data={"pcb_file": pcb, "dsn_path": dsn_out},
            )

        return ok({
            "dsn_path": str(dsn_result),
            "pcb_file": pcb,
            "dsn_size_bytes": dsn_result.stat().st_size if dsn_result.exists() else 0,
        }, message=f"DSN staged at {dsn_result}")

    except Exception as e:
        return error(f"export_dsn failed: {e}", error_detail=str(e))


def _run_freerouting(
    dsn_path: str,
    ses_path: str | None,
    max_passes: int,
    timeout_sec: int,
    use_docker: bool,
    **kwargs,
) -> dict[str, Any]:
    """Execute Freerouting on a DSN file with all CLI flags."""
    try:
        from ..routing.freerouting_runner import run_freerouting, run_freerouting_docker

        ses_out = ses_path or str(Path(dsn_path).with_suffix(".ses"))

        if use_docker:
            result = run_freerouting_docker(dsn_path, ses_out, max_passes, timeout_sec)
        else:
            result = run_freerouting(dsn_path, ses_out, max_passes, timeout_sec, **kwargs)

        if not result.success:
            return error(
                f"Freerouting failed: {result.error}",
                data={
                    "mode": result.mode,
                    "log_tail": result.log[-2000:] if result.log else "",
                    "time_seconds": result.time_seconds,
                    "ses_path": str(result.ses_path) if result.ses_path else None,
                },
            )

        return ok({
            "ses_path": str(result.ses_path),
            "mode": result.mode,
            "time_seconds": round(result.time_seconds, 1),
            "unrouted_nets": result.unrouted_nets or [],
            "unrouted_count": len(result.unrouted_nets or []),
            "log_tail": result.log[-2000:] if result.log else "",
        }, message=f"Freerouting completed in {result.time_seconds:.1f}s — {len(result.unrouted_nets or [])} unrouted")

    except Exception as e:
        return error(f"run_freerouting failed: {e}", error_detail=str(e))


def _import_ses(board: Any, ses_path: str, remove_existing: bool, dry_run: bool) -> dict[str, Any]:
    """Apply SES routing results to the live board via IPC API."""
    try:
        from ..routing.ses_parser import ses_to_kipy_items

        ses_file = Path(ses_path)
        if not ses_file.exists():
            return error(f"SES file not found: {ses_path}")

        ses_text = ses_file.read_text(encoding="utf-8", errors="replace")
        tracks, vias, route_info = ses_to_kipy_items(ses_text)

        if dry_run:
            return ok({
                "dry_run": True,
                "tracks_to_create": len(tracks),
                "vias_to_create": len(vias),
                "nets": sorted(route_info.net_names),
                "warnings": route_info.warnings,
                "remove_existing_tracks": remove_existing,
            })

        removed_tracks = 0
        removed_vias = 0

        # Remove existing tracks/vias to avoid duplication
        if remove_existing:
            try:
                existing_tracks = list(board.get_tracks())
                existing_vias = list(board.get_vias())
                all_ids = [
                    str(getattr(t, "id", ""))
                    for t in existing_tracks + existing_vias
                    if str(getattr(t, "id", ""))
                ]
                if all_ids:
                    from kipy.common_types import KIID

                    kiids = [KIID(i) for i in all_ids]
                    board.remove_items_by_id(kiids)
                    removed_tracks = len(existing_tracks)
                    removed_vias = len(existing_vias)
                    logger.info(
                        "Removed %d existing tracks and %d vias before SES import",
                        removed_tracks,
                        removed_vias,
                    )
            except Exception as e:
                logger.warning("Could not remove existing tracks: %s — proceeding with import", e)

        # Create new tracks and vias
        created_count = 0
        if tracks:
            created = board.create_items(tracks)
            created_count += len(created)
        if vias:
            created = board.create_items(vias)
            created_count += len(created)

        return ok({
            "tracks_created": len(tracks),
            "vias_created": len(vias),
            "total_items_created": created_count,
            "tracks_removed": removed_tracks,
            "vias_removed": removed_vias,
            "nets_routed": sorted(route_info.net_names),
            "warnings": route_info.warnings,
        }, message=f"Imported {len(tracks)} tracks and {len(vias)} vias from SES")

    except Exception as e:
        return error(f"import_ses failed: {e}", error_detail=str(e))


def _autoroute_board(
    board: Any,
    pcb_file: str | None,
    dsn_path: str | None,
    ses_path: str | None,
    max_passes: int,
    timeout_sec: int,
    use_docker: bool,
    dry_run: bool,
) -> dict[str, Any]:
    """Convenience: export DSN → run Freerouting → import SES."""
    if dry_run:
        return ok({
            "dry_run": True,
            "pipeline": [
                "1. export_dsn (SWIG or sidecar)",
                f"2. run_freerouting (max_passes={max_passes}, timeout={timeout_sec}s)",
                "3. import_ses (remove existing tracks, create new)",
            ],
        })

    # Step 1: Export DSN
    export_result = _export_dsn(board, pcb_file, dsn_path)
    if not export_result.get("ok"):
        return error(f"autoroute_board failed at export_dsn: {export_result.get('error')}")

    actual_dsn = export_result["data"]["dsn_path"]

    # Step 2: Run Freerouting
    route_result = _run_freerouting(actual_dsn, ses_path, max_passes, timeout_sec, use_docker)
    if not route_result.get("ok"):
        return error(f"autoroute_board failed at run_freerouting: {route_result.get('error')}")

    actual_ses = route_result["data"]["ses_path"]

    # Step 3: Import SES
    import_result = _import_ses(board, actual_ses, remove_existing=True, dry_run=False)
    if not import_result.get("ok"):
        return error(f"autoroute_board failed at import_ses: {import_result.get('error')}")

    # Combine results
    return ok({
        "status": "success",
        "dsn_path": actual_dsn,
        "ses_path": actual_ses,
        "freerouting_mode": route_result["data"]["mode"],
        "freerouting_time_seconds": route_result["data"]["time_seconds"],
        "unrouted_nets": route_result["data"]["unrouted_nets"],
        "unrouted_count": route_result["data"]["unrouted_count"],
        "tracks_created": import_result["data"]["tracks_created"],
        "vias_created": import_result["data"]["vias_created"],
        "tracks_removed": import_result["data"]["tracks_removed"],
        "vias_removed": import_result["data"]["vias_removed"],
        "warnings": import_result["data"].get("warnings", []),
    }, message=(
        f"Board routed: {import_result['data']['tracks_created']} tracks, "
        f"{import_result['data']['vias_created']} vias created, "
        f"{route_result['data']['unrouted_count']} nets unrouted"
    ))


# ---------------------------------------------------------------------------
# CLEANUP OPERATIONS
# ---------------------------------------------------------------------------


def _remove_dangling_tracks(board: Any, dry_run: bool) -> dict[str, Any]:
    """Find and remove track segments not connected to any pad or via."""
    try:
        tracks = list(board.get_tracks())
        pads = list(board.get_pads())
        vias = list(board.get_vias())

        # Collect all pad and via positions
        pad_via_positions = []
        for pad in pads:
            pos = _get_pad_position(pad)
            if pos:
                pad_via_positions.append(pos)
        for via in vias:
            pos = _get_via_position(via)
            if pos:
                pad_via_positions.append(pos)

        tolerance_nm = 100000  # 0.1mm
        dangling_ids: list[str] = []
        dangling_info: list[dict] = []

        for track in tracks:
            track_id = str(getattr(track, "id", ""))
            start = _get_track_start(track)
            end = _get_track_end(track)

            start_connected = any(_positions_match(start, p, tolerance_nm) for p in pad_via_positions)
            end_connected = any(_positions_match(end, p, tolerance_nm) for p in pad_via_positions)

            # Also check if endpoints connect to other tracks of the same net
            if not start_connected or not end_connected:
                net = getattr(track.net, "name", "") if hasattr(track, "net") else ""
                same_net_tracks = [t for t in tracks if getattr(t.net, "name", "") == net and str(getattr(t, "id", "")) != track_id]

                if not start_connected:
                    for other in same_net_tracks:
                        other_start = _get_track_start(other)
                        other_end = _get_track_end(other)
                        if _positions_match(start, other_start, tolerance_nm) or _positions_match(start, other_end, tolerance_nm):
                            start_connected = True
                            break

                if not end_connected:
                    for other in same_net_tracks:
                        other_start = _get_track_start(other)
                        other_end = _get_track_end(other)
                        if _positions_match(end, other_start, tolerance_nm) or _positions_match(end, other_end, tolerance_nm):
                            end_connected = True
                            break

            if not start_connected or not end_connected:
                dangling_ids.append(track_id)
                dangling_info.append({
                    "id": track_id,
                    "net": getattr(track.net, "name", "") if hasattr(track, "net") else "",
                    "start_unconnected": not start_connected,
                    "end_unconnected": not end_connected,
                })

        if dry_run:
            return ok({
                "dry_run": True,
                "dangling_count": len(dangling_ids),
                "dangling_tracks": dangling_info[:50],
            })

        if not dangling_ids:
            return ok({"removed_count": 0}, message="No dangling tracks found")

        # Remove dangling tracks
        from kipy.common_types import KIID

        kiids = [KIID(i) for i in dangling_ids if i]
        board.remove_items_by_id(kiids)

        return ok({
            "removed_count": len(dangling_ids),
            "removed_ids": dangling_ids[:50],
        }, message=f"Removed {len(dangling_ids)} dangling track(s)")

    except Exception as e:
        return error(f"remove_dangling_tracks failed: {e}", error_detail=str(e))


def _thermal_via_grid(
    board: Any,
    reference: str | None,
    pin_number: str | None,
    area: list[float] | None,
    grid_spacing_mm: float,
    via_drill_mm: float,
    via_size_mm: float,
    net_name: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    """Generate a grid of thermal relief vias under a pad or in an area."""
    try:
        from ..serializers.board_items import make_via

        # Determine the area to fill with vias
        if reference:
            # Find the footprint and its pad
            footprints = list(board.get_footprints())
            fp = next(
                (f for f in footprints if getattr(f.reference_field.text, "value", "") == reference),
                None,
            )
            if not fp:
                return error(f"Footprint {reference} not found")

            pads = list(fp.pads) if hasattr(fp, "pads") else []
            if pin_number:
                pad = next((p for p in pads if getattr(p, "number", "") == pin_number), None)
                if not pad:
                    return error(f"Pad {pin_number} not found on {reference}")
                pad_pos = _get_pad_position(pad)
                # Use a small area around the pad
                center_x = nm_to_mm(pad_pos[0])
                center_y = nm_to_mm(pad_pos[1])
                area_bounds = [center_x - 1.0, center_y - 1.0, center_x + 1.0, center_y + 1.0]
                if not net_name:
                    net_name = getattr(pad.net, "name", "") if hasattr(pad, "net") else ""
            else:
                # Use footprint bounding box
                fp_pos = _get_fp_position(fp)
                center_x = nm_to_mm(fp_pos[0])
                center_y = nm_to_mm(fp_pos[1])
                area_bounds = [center_x - 2.0, center_y - 2.0, center_x + 2.0, center_y + 2.0]

        elif area and len(area) >= 4:
            area_bounds = area[:4]
        else:
            return error("thermal_via_grid requires reference or area parameter")

        x1, y1, x2, y2 = area_bounds
        if not net_name:
            return error("thermal_via_grid requires net_name (or reference with pad that has a net)")

        # Generate via positions
        via_positions: list[tuple[float, float]] = []
        x = x1 + grid_spacing_mm / 2
        while x < x2:
            y = y1 + grid_spacing_mm / 2
            while y < y2:
                via_positions.append((round(x, 4), round(y, 4)))
                y += grid_spacing_mm
            x += grid_spacing_mm

        if dry_run:
            return ok({
                "dry_run": True,
                "via_count": len(via_positions),
                "area": [x1, y1, x2, y2],
                "grid_spacing_mm": grid_spacing_mm,
                "via_size_mm": via_size_mm,
                "via_drill_mm": via_drill_mm,
                "net_name": net_name,
            })

        # Create vias
        via_objects = []
        for vx, vy in via_positions:
            via = make_via(
                x_mm=vx,
                y_mm=vy,
                drill_mm=via_drill_mm,
                size_mm=via_size_mm,
                net_name=net_name,
                via_type="through",
            )
            via_objects.append(via)

        if via_objects:
            created = board.create_items(via_objects)
            return ok({
                "vias_created": len(created),
                "area": [x1, y1, x2, y2],
                "grid_spacing_mm": grid_spacing_mm,
                "net_name": net_name,
            }, message=f"Created {len(created)} thermal vias for net '{net_name}'")

        return ok({"vias_created": 0}, message="No vias generated (area too small or grid spacing too large)")

    except Exception as e:
        return error(f"thermal_via_grid failed: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# Helper functions — position extraction and geometric utilities
# ---------------------------------------------------------------------------


def _get_pad_position(pad: Any) -> tuple[int, int]:
    """Get pad position in nm."""
    try:
        pos = pad.position
        return (int(pos.x), int(pos.y))
    except Exception:
        return (0, 0)


def _get_pad_reference(pad: Any) -> str:
    """Get the parent footprint reference for a pad."""
    try:
        parent = getattr(pad, "parent", None)
        if parent:
            return getattr(parent.reference_field.text, "value", "")
    except Exception:
        pass
    return ""


def _get_pad_number(pad: Any) -> str:
    """Get the pad number/name."""
    return str(getattr(pad, "number", ""))


def _get_track_start(track: Any) -> tuple[int, int]:
    """Get track start position in nm."""
    try:
        return (int(track.start.x), int(track.start.y))
    except Exception:
        return (0, 0)


def _get_track_end(track: Any) -> tuple[int, int]:
    """Get track end position in nm."""
    try:
        return (int(track.end.x), int(track.end.y))
    except Exception:
        return (0, 0)


def _get_via_position(via: Any) -> tuple[int, int]:
    """Get via position in nm."""
    try:
        return (int(via.position.x), int(via.position.y))
    except Exception:
        return (0, 0)


def _get_fp_position(fp: Any) -> tuple[int, int]:
    """Get footprint position in nm."""
    try:
        return (int(fp.position.x), int(fp.position.y))
    except Exception:
        return (0, 0)


def _positions_match(p1: tuple[int, int], p2: tuple[int, int], tolerance: int) -> bool:
    """Check if two positions are within tolerance (nm)."""
    return abs(p1[0] - p2[0]) <= tolerance and abs(p1[1] - p2[1]) <= tolerance


def _distance_nm(p1: tuple[int, int], p2: tuple[int, int]) -> float:
    """Euclidean distance between two points in nm."""
    return math.sqrt((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2)


# ---------------------------------------------------------------------------
# API SERVER MANAGEMENT HELPERS
# ---------------------------------------------------------------------------


def _get_api_client(host: str = "127.0.0.1", port: int = 37864):
    """Create a FreeroutingApiClient for the given host:port."""
    from ..routing.api_client import FreeroutingApiClient

    return FreeroutingApiClient(base_url=f"http://{host}:{port}")


def _start_routing_server(host: str, port: int, authentication: bool) -> dict[str, Any]:
    """Start Freerouting as a background API server."""
    try:
        from ..routing.server_manager import start_server

        result = start_server(host=host, port=port, authentication=authentication)
        return ok(result, message=f"Freerouting API server: {result.get('status', 'unknown')}")
    except Exception as e:
        return error(f"Failed to start routing server: {e}", error_detail=str(e))


def _stop_routing_server() -> dict[str, Any]:
    """Stop the Freerouting API server."""
    try:
        from ..routing.server_manager import stop_server

        result = stop_server()
        return ok(result, message=f"Server: {result.get('status', 'unknown')}")
    except Exception as e:
        return error(f"Failed to stop routing server: {e}", error_detail=str(e))


def _get_routing_server_status(host: str, port: int) -> dict[str, Any]:
    """Check if the Freerouting API server is running."""
    try:
        from ..routing.server_manager import get_server_status

        result = get_server_status(host=host, port=port)
        return ok(result, message=f"Server running: {result.get('running', False)}")
    except Exception as e:
        return error(f"Failed to get server status: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# API SESSION/JOB MANAGEMENT HELPERS
# ---------------------------------------------------------------------------


def _create_routing_session(host: str, port: int) -> dict[str, Any]:
    """Create a routing session on the API server."""
    try:
        client = _get_api_client(host, port)
        result = client.create_session()
        return ok(result, message=f"Session created: {result.get('id', 'unknown')}")
    except Exception as e:
        return error(f"Failed to create session: {e}", error_detail=str(e))


def _enqueue_routing_job(host: str, port: int, session_id: str, job_name: str) -> dict[str, Any]:
    """Enqueue a routing job."""
    try:
        client = _get_api_client(host, port)
        result = client.enqueue_job(session_id, job_name)
        return ok(result, message=f"Job enqueued: {result.get('id', 'unknown')}")
    except Exception as e:
        return error(f"Failed to enqueue job: {e}", error_detail=str(e))


def _update_routing_settings(host: str, port: int, job_id: str, settings: dict) -> dict[str, Any]:
    """Update router settings for a job."""
    try:
        client = _get_api_client(host, port)
        result = client.update_job_settings(job_id, settings)
        return ok(result, message="Settings updated")
    except Exception as e:
        return error(f"Failed to update settings: {e}", error_detail=str(e))


def _start_routing_job(host: str, port: int, job_id: str) -> dict[str, Any]:
    """Start a queued routing job."""
    try:
        client = _get_api_client(host, port)
        result = client.start_job(job_id)
        return ok(result, message=f"Job started: {job_id}")
    except Exception as e:
        return error(f"Failed to start job: {e}", error_detail=str(e))


def _get_routing_job_status(host: str, port: int, job_id: str) -> dict[str, Any]:
    """Get routing job status and progress."""
    try:
        client = _get_api_client(host, port)
        result = client.get_job(job_id)
        state = result.get("state", "UNKNOWN")
        return ok(result, message=f"Job {job_id}: {state}")
    except Exception as e:
        return error(f"Failed to get job status: {e}", error_detail=str(e))


def _download_routing_result(host: str, port: int, job_id: str, fmt: str, output_path: str | None) -> dict[str, Any]:
    """Download routing result from a completed job."""
    try:
        client = _get_api_client(host, port)
        if fmt.lower() == "json":
            result = client.download_output_json(job_id, output_path)
        else:
            result = client.download_output(job_id, output_path)

        stats = result.get("statistics", {})
        return ok(
            {
                "job_id": job_id,
                "format": fmt,
                "output_path": output_path,
                "statistics": stats,
                "size": result.get("size", 0),
            },
            message=f"Downloaded {fmt} output ({result.get('size', 0)} bytes)"
            + (f" → {output_path}" if output_path else ""),
        )
    except Exception as e:
        return error(f"Failed to download result: {e}", error_detail=str(e))


def _get_routing_drc(host: str, port: int, job_id: str) -> dict[str, Any]:
    """Get DRC report for a routing job."""
    try:
        client = _get_api_client(host, port)
        result = client.get_job_drc(job_id)
        violations = result.get("violations", [])
        unconnected = result.get("unconnected_items", [])
        return ok(
            result,
            message=f"DRC: {len(violations)} violations, {len(unconnected)} unconnected",
        )
    except Exception as e:
        return error(f"Failed to get DRC: {e}", error_detail=str(e))


def _cancel_routing_job(host: str, port: int, job_id: str) -> dict[str, Any]:
    """Cancel a routing job."""
    try:
        client = _get_api_client(host, port)
        result = client.cancel_job(job_id)
        return ok(result, message=f"Job cancelled: {job_id}")
    except Exception as e:
        return error(f"Failed to cancel job: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# API QUERY HELPERS
# ---------------------------------------------------------------------------


def _list_routing_sessions(host: str, port: int) -> dict[str, Any]:
    """List all routing sessions."""
    try:
        client = _get_api_client(host, port)
        result = client.list_sessions()
        return ok({"sessions": result, "count": len(result)}, message=f"{len(result)} sessions")
    except Exception as e:
        return error(f"Failed to list sessions: {e}", error_detail=str(e))


def _list_routing_jobs(host: str, port: int, session_id: str | None) -> dict[str, Any]:
    """List routing jobs for a session (or all jobs)."""
    try:
        client = _get_api_client(host, port)
        result = client.list_jobs(session_id or "all")
        return ok({"jobs": result, "count": len(result)}, message=f"{len(result)} jobs")
    except Exception as e:
        return error(f"Failed to list jobs: {e}", error_detail=str(e))


def _get_routing_job_logs(host: str, port: int, job_id: str) -> dict[str, Any]:
    """Get log entries for a routing job."""
    try:
        client = _get_api_client(host, port)
        result = client.get_job_logs(job_id)
        return ok({"logs": result, "count": len(result)}, message=f"{len(result)} log entries")
    except Exception as e:
        return error(f"Failed to get job logs: {e}", error_detail=str(e))


def _get_routing_environment(host: str, port: int) -> dict[str, Any]:
    """Get environment info from the API server."""
    try:
        client = _get_api_client(host, port)
        result = client.get_environment()
        return ok(result, message="Environment info retrieved")
    except Exception as e:
        return error(f"Failed to get environment: {e}", error_detail=str(e))


def _monitor_routing_session(host: str, port: int, session_id: str) -> dict[str, Any]:
    """Bind a session to the GUI visualizer."""
    try:
        client = _get_api_client(host, port)
        result = client.monitor_session(session_id)
        return ok(result, message=f"Session {session_id} bound to visualizer")
    except Exception as e:
        return error(f"Failed to monitor session: {e}", error_detail=str(e))


def _download_java_for_routing() -> dict[str, Any]:
    """Download Java 21+ JRE from Adoptium for the API server."""
    try:
        from ..routing.java_utils import (
            find_java_for_api_server,
            download_jre,
            detect_os_architecture,
            JAVA_MIN_MAJOR_FOR_API,
        )

        # Check if Java 21+ already exists.
        existing = find_java_for_api_server()
        if existing:
            return ok(
                {"java_path": existing, "already_available": True},
                message=f"Java {JAVA_MIN_MAJOR_FOR_API}+ already available: {existing}",
            )

        # Download.
        os_name, arch = detect_os_architecture()
        java_path = download_jre(JAVA_MIN_MAJOR_FOR_API)

        if java_path:
            return ok(
                {
                    "java_path": java_path,
                    "version": JAVA_MIN_MAJOR_FOR_API,
                    "os": os_name,
                    "arch": arch,
                    "downloaded": True,
                },
                message=f"Java {JAVA_MIN_MAJOR_FOR_API} downloaded to {java_path}",
            )
        else:
            return error(
                "Failed to download Java JRE. Install manually from "
                "https://adoptium.net/temurin/releases/"
            )
    except Exception as e:
        return error(f"Failed to download Java: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# BOARD UPLOAD HELPERS
# ---------------------------------------------------------------------------


def _upload_file_for_routing(host: str, port: int, job_id: str, file_path: str, mode: str) -> dict[str, Any]:
    """Upload a DSN or SES file to a job."""
    try:
        client = _get_api_client(host, port)
        result = client.upload_dsn(job_id, file_path)
        return ok(result, message=f"Uploaded {mode} file: {file_path}")
    except Exception as e:
        return error(f"Failed to upload file: {e}", error_detail=str(e))


def _upload_board_json(board: Any, job_id: str, host: str, port: int) -> dict[str, Any]:
    """Serialize live board to Freerouting JSON and upload to a job."""
    try:
        from ..routing.board_json import serialize_board_to_freerouting_json

        # Gather all board data from IPC API.
        board_info = board.get_info()
        footprints = board.get_footprints()
        pads = board.get_pads()
        tracks = board.get_tracks()
        vias = board.get_vias()
        zones = board.get_zones()
        nets = board.get_nets()

        # Optional data (may not be available on all KiCad versions).
        net_classes = None
        stackup = None
        design_rules = None
        shapes = None
        try:
            from .. import config as cfg

            if hasattr(board, "get_net_classes"):
                net_classes = board.get_net_classes()
        except Exception:
            pass
        try:
            if hasattr(board, "get_stackup"):
                stackup = board.get_stackup()
        except Exception:
            pass
        try:
            if hasattr(board, "get_design_rules"):
                design_rules = board.get_design_rules()
        except Exception:
            pass
        try:
            if hasattr(board, "get_shapes"):
                shapes = board.get_shapes()
        except Exception:
            pass

        # Serialize to Freerouting JSON.
        json_str = serialize_board_to_freerouting_json(
            board_info=board_info,
            footprints=footprints,
            pads=pads,
            tracks=tracks,
            vias=vias,
            zones=zones,
            nets=nets,
            net_classes=net_classes,
            stackup=stackup,
            design_rules=design_rules,
            shapes=shapes,
        )

        # Upload to the job.
        client = _get_api_client(host, port)
        result = client.upload_board_json(job_id, json_str)

        return ok(
            {
                "job_id": job_id,
                "json_size": len(json_str),
                "components": len(footprints),
                "nets": len(nets),
                "tracks": len(tracks),
                "vias": len(vias),
            },
            message=f"Uploaded board JSON ({len(json_str)} bytes, {len(footprints)} components)",
        )
    except Exception as e:
        return error(f"Failed to upload board JSON: {e}", error_detail=str(e))


# ---------------------------------------------------------------------------
# COMPOSITE: route_via_api (full async pipeline)
# ---------------------------------------------------------------------------


def _route_via_api(
    mode: str = "dsn",
    host: str = "127.0.0.1",
    port: int = 37864,
    max_passes: int = 16,
    timeout_sec: int = 300,
    poll_interval: float = 2.0,
    output_path: str | None = None,
    auto_apply: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Full async routing pipeline via the Freerouting API server.

    Steps:
    1. Ensure server is running (start if needed)
    2. Create session
    3. Enqueue job
    4. Upload board (DSN file or live JSON)
    5. Update settings (max_passes)
    6. Start job
    7. Poll until complete
    8. Download result
    9. Optionally apply result to live board
    """
    try:
        from ..routing.server_manager import start_server, get_server_status
        from ..routing.api_client import FreeroutingApiClient, TERMINAL_JOB_STATES

        if dry_run:
            return ok({
                "dry_run": True,
                "pipeline": [
                    f"1. Ensure server at http://{host}:{port}",
                    f"2. Create session",
                    f"3. Enqueue job",
                    f"4. Upload board (mode={mode})",
                    f"5. Update settings (max_passes={max_passes})",
                    f"6. Start job",
                    f"7. Poll every {poll_interval}s (timeout={timeout_sec}s)",
                    f"8. Download result ({'JSON' if mode == 'json' else 'SES'})",
                    f"9. {'Apply to board' if auto_apply else 'Skip apply'}",
                ],
            })

        # Step 1: Ensure server is running.
        status = get_server_status(host=host, port=port)
        if not status["running"]:
            logger.info("Starting Freerouting API server...")
            start_result = start_server(host=host, port=port)
            if start_result.get("status") not in ("started", "already_running"):
                return error(f"Failed to start server: {start_result}")

        client = FreeroutingApiClient(base_url=f"http://{host}:{port}")

        # Step 2: Create session.
        session = client.create_session()
        session_id = session.get("id")
        if not session_id:
            return error("Failed to create session")

        # Step 3: Enqueue job.
        job = client.enqueue_job(session_id, "route_via_api")
        job_id = job.get("id")
        if not job_id:
            return error("Failed to enqueue job")

        # Step 4: Upload board.
        if mode == "json":
            board, err = _need_board()
            if err:
                return err
            upload_result = _upload_board_json(board, job_id, host, port)
            if not upload_result.get("ok"):
                return error(f"Upload failed: {upload_result.get('error')}")
        elif mode == "dsn":
            board, err = _need_board()
            if err:
                return err
            # Export DSN first.
            export_result = _export_dsn(board, None, None)
            if not export_result.get("ok"):
                return error(f"DSN export failed: {export_result.get('error')}")
            dsn_path = export_result["data"]["dsn_path"]
            client.upload_dsn(job_id, dsn_path)
        else:
            return error(f"Unknown mode: {mode}. Use 'dsn' or 'json'.")

        # Step 5: Update settings.
        client.update_job_settings(job_id, {
            "max_passes": max_passes,
            "max_threads": 1,  # Single-thread for DRC safety
        })

        # Step 6: Start job.
        client.start_job(job_id)

        # Step 7: Poll until complete.
        import time

        start_time = time.time()
        final_state = "UNKNOWN"
        final_info = {}

        while time.time() - start_time < timeout_sec:
            info = client.get_job(job_id)
            state = info.get("state", "UNKNOWN")
            final_state = state
            final_info = info

            if state == "COMPLETED":
                break
            if state in TERMINAL_JOB_STATES - {"COMPLETED"}:
                return error(f"Job ended with state: {state}")

            time.sleep(poll_interval)
        else:
            return error(f"Job timed out after {timeout_sec}s (last state: {final_state})")

        # Step 8: Download result.
        if mode == "json":
            result = client.download_output_json(job_id, output_path)
        else:
            result = client.download_output(job_id, output_path)

        stats = result.get("statistics", final_info.get("statistics", {}))

        response = {
            "job_id": job_id,
            "session_id": session_id,
            "state": final_state,
            "statistics": stats,
            "output_path": output_path,
        }

        # Step 9: Optionally apply result to board.
        if auto_apply and mode == "json":
            board, err = _need_board()
            if err:
                response["apply_error"] = "No board for auto_apply"
            else:
                try:
                    from ..routing.board_json import apply_routing_result_json

                    items = apply_routing_result_json(result)
                    if items:
                        # Remove existing tracks first.
                        existing_tracks = board.get_tracks()
                        if existing_tracks:
                            track_ids = [t.id for t in existing_tracks if hasattr(t, "id")]
                            if track_ids:
                                board.remove_items(track_ids)
                        # Create new items.
                        created = board.create_items(items)
                        response["applied_items"] = len(created)
                except Exception as apply_err:
                    response["apply_error"] = str(apply_err)

        return ok(response, message=f"Routing complete: {stats}")

    except Exception as e:
        return error(f"route_via_api failed: {e}", error_detail=str(e))


def _find_nearest_pad(
    pos: tuple[int, int], pads: list, tolerance: int
) -> int | None:
    """Find the index of the nearest pad within tolerance."""
    for i, pad in enumerate(pads):
        pad_pos = _get_pad_position(pad)
        if _positions_match(pos, pad_pos, tolerance):
            return i
    return None


def _classify_by_lib_id(lib_id: str) -> tuple[str, dict]:
    """Classify a footprint by its library ID.

    Returns (type, extra_info) where type is one of:
    BGA, QFN_LQFP, CONNECTOR, DENSE_UNKNOWN, STANDARD
    """
    lib_upper = lib_id.upper()

    if "BGA" in lib_upper:
        # Try to extract grid size from lib_id
        import re

        grid_match = re.search(r"(\d+)x\d+", lib_id)
        grid = grid_match.group(0) if grid_match else None
        pitch_match = re.search(r"(\d+\.?\d*)x(\d+\.?\d*)mm", lib_id)
        pitch = pitch_match.group(0) if pitch_match else None
        return "BGA", {"grid": grid, "pitch": pitch}

    if any(k in lib_upper for k in ("QFN", "LQFP", "TQFP", "SQFP")):
        return "QFN_LQFP", {}

    if "CONNECTOR" in lib_upper or lib_upper.startswith("CONN"):
        return "CONNECTOR", {}

    if any(k in lib_upper for k in ("TSSOP", "SSOP", "MSOP", "VQFN", "HQFN")):
        return "QFN_LQFP", {}

    return "STANDARD", {}


def _classify_by_geometry(pads: list) -> tuple[str, dict]:
    """Classify a footprint by analyzing pad positions.

    Fallback for footprints with unknown lib_id.
    Detects BGA-like grid patterns and QFN-like perimeter patterns.
    """
    if len(pads) < 4:
        return "STANDARD", {}

    positions = [_get_pad_position(p) for p in pads]
    xs = sorted(set(p[0] for p in positions))
    ys = sorted(set(p[1] for p in positions))

    # Check for grid pattern (BGA-like)
    if len(xs) >= 3 and len(ys) >= 3:
        # Check if pads form a regular grid
        x_diffs = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
        y_diffs = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
        if x_diffs and y_diffs:
            x_uniform = max(x_diffs) - min(x_diffs) < 100000  # 0.1mm tolerance
            y_uniform = max(y_diffs) - min(y_diffs) < 100000
            if x_uniform and y_uniform:
                pitch = round(nm_to_mm(x_diffs[0]), 3)
                return "BGA_LIKE", {"grid": f"{len(xs)}x{len(ys)}", "pitch_mm": pitch}

    # Check for perimeter pattern (QFN-like)
    if len(xs) <= 4 and len(ys) <= 4 and len(pads) >= 8:
        return "QFN_LIKE", {}

    return "DENSE_UNKNOWN", {"pad_count": len(pads)}


# ---------------------------------------------------------------------------
# Union-Find for connectivity analysis
# ---------------------------------------------------------------------------


class _UnionFind:
    """Simple union-find data structure for connectivity analysis."""

    def __init__(self, n: int):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]  # Path compression
            x = self.parent[x]
        return x

    def union(self, x: int, y: int) -> None:
        px, py = self.find(x), self.find(y)
        if px == py:
            return
        if self.rank[px] < self.rank[py]:
            px, py = py, px
        self.parent[py] = px
        if self.rank[px] == self.rank[py]:
            self.rank[px] += 1

    def components(self) -> list[list[int]]:
        """Return list of connected components."""
        comp_map: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            root = self.find(i)
            comp_map.setdefault(root, []).append(i)
        return list(comp_map.values())
