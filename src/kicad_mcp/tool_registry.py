"""
Dynamic Tool Registry — progressive disclosure for context economy.

Instead of always exposing all 22 routers (~280-306 operations), this registry
supports three modes:

  - **dynamic**: Only 3 meta-tools visible. The LLM discovers categories via
    `kicad_discover`, then loads toolsets on demand via `kicad_load_toolset`.
    Calculator and system toolsets are always loaded (no KiCad needed).
  - **router** (default): All 22 routers visible. Current default behavior.
  - **full**: All operations as individual tools (future expansion).

This keeps the LLM's context window small while giving access to everything.
"""

from __future__ import annotations

from typing import Any

from .framework import _REGISTERED_TOOLS, error, ok, tool

# ---------------------------------------------------------------------------
# Toolset categories — groups of routers that are loaded together
# ---------------------------------------------------------------------------

TOOLSETS: dict[str, dict[str, Any]] = {
    "system": {
        "description": "KiCad connection, version, capabilities, multi-instance management",
        "routers": ["kicad_system"],
        "always_loaded": True,
    },
    "board": {
        "description": "PCB editing via IPC API: CRUD, queries, setup, commits, selection, force-directed placement",
        "routers": ["kicad_board", "kicad_placement"],
    },
    "exports": {
        "description": "All PCB export formats (25+), DRC, imports, upgrades via kicad-cli",
        "routers": ["kicad_board_export", "kicad_board_check"],
    },
    "schematic": {
        "description": "Schematic ERC, exports (PDF/BOM/netlist), upgrade via kicad-cli",
        "routers": ["kicad_schematic"],
    },
    "schematic_edit": {
        "description": "Pure-Python schematic creation and editing via kicad-sch-api (no KiCad needed)",
        "routers": ["kicad_schematic_edit"],
    },
    "libraries": {
        "description": "Footprint/symbol SVG export, library search, gerber tools, jobsets, worksheet files",
        "routers": ["kicad_footprint", "kicad_symbol", "kicad_gerber", "kicad_jobset", "kicad_library", "kicad_worksheet"],
    },
    "analysis": {
        "description": "Signal/power integrity, pin analysis, SPICE simulation, code generation, design lint, SI/PI/EMC tools",
        "routers": ["kicad_analysis", "kicad_codegen", "kicad_analysis_tools"],
    },
    "calculators": {
        "description": "Pure-math PCB calculators (track width, via, RF, impedance) — no KiCad needed",
        "routers": ["kicad_calculator"],
        "always_loaded": True,
    },
    "legacy": {
        "description": "Legacy SWIG pcbnew operations (autoroute, panelize, silkscreen-fix) — KiCad <=10",
        "routers": ["kicad_swig"],
    },
    "routing": {
        "description": "Algorithmic PCB routing: CLI pipeline (DSN→SES→IPC), async API pipeline (REST server, sessions, jobs, DRC), board JSON bridge, analysis tools, cleanup",
        "routers": ["kicad_routing"],
    },
    "workflow": {
        "description": "High-level composers: manufacturing package, design check, project creation, quality gates, checkpoints",
        "routers": ["kicad_workflow", "kicad_project", "kicad_quality_gates"],
    },
}

# Track which toolsets are currently loaded (for dynamic mode)
_loaded_toolsets: set[str] = set()

#: The active tool mode
_tool_mode: str = "router"  # "dynamic", "router", or "full"


def set_tool_mode(mode: str) -> None:
    """Set the active tool mode globally."""
    global _tool_mode
    _tool_mode = mode
    if mode == "dynamic":
        # In dynamic mode, start with always-loaded toolsets only
        _loaded_toolsets.clear()
        for ts_name, ts in TOOLSETS.items():
            if ts.get("always_loaded"):
                _loaded_toolsets.add(ts_name)
    elif mode == "router":
        # In router mode, all toolsets are "loaded"
        _loaded_toolsets.update(TOOLSETS.keys())


def get_tool_mode() -> str:
    """Get the active tool mode."""
    return _tool_mode


def get_visible_tools() -> list[str]:
    """
    Get the list of tool names visible in the current mode.

    - dynamic: only discover/load meta-tools + always-loaded routers
    - router: all registered routers
    - full: all registered tools (same as router for now)
    """
    if _tool_mode == "dynamic":
        visible = ["kicad_discover", "kicad_load_toolset", "kicad_unload_toolset",
                   "kicad_set_profile", "kicad_get_capabilities", "kicad_search_tools"]
        # Add always-loaded routers
        for ts_name in _loaded_toolsets:
            ts = TOOLSETS.get(ts_name, {})
            for router_name in ts.get("routers", []):
                if router_name in _REGISTERED_TOOLS:
                    visible.append(router_name)
        return visible
    # router or full mode: show everything
    return list(_REGISTERED_TOOLS.keys())


def load_toolset(name: str) -> dict[str, Any]:
    """Load a toolset by name (makes its routers visible in dynamic mode).

    Also triggers preemptive background download of any dependencies required
    by this toolset (e.g. kicad-sch-api for schematic_edit, kipy for board).
    The download runs as an asyncio background task so it doesn't block.
    """
    if name not in TOOLSETS:
        available = list(TOOLSETS.keys())
        return error(f"Unknown toolset: {name!r}. Available: {available}")
    _loaded_toolsets.add(name)
    ts = TOOLSETS[name]
    routers = [r for r in ts["routers"] if r in _REGISTERED_TOOLS]

    # Preemptive background download of dependencies for this toolset.
    # The LLM has now seen the tool list, so proactively install deps.
    try:
        from .deps import preload_for_toolset
        preload_for_toolset(name)
    except Exception:
        pass  # Don't fail the load if preload has issues

    return ok({
        "toolset": name,
        "description": ts["description"],
        "routers_loaded": routers,
        "all_loaded_toolsets": sorted(_loaded_toolsets),
    }, message=f"Loaded toolset '{name}' with {len(routers)} router(s)")


def unload_toolset(name: str) -> dict[str, Any]:
    """Unload a toolset by name (hides its routers in dynamic mode)."""
    if name not in TOOLSETS:
        return error(f"Unknown toolset: {name!r}")
    if TOOLSETS[name].get("always_loaded"):
        return error(f"Cannot unload always-loaded toolset: {name!r}")
    _loaded_toolsets.discard(name)
    return ok({
        "toolset": name,
        "all_loaded_toolsets": sorted(_loaded_toolsets),
    }, message=f"Unloaded toolset '{name}'")


def discover_toolsets() -> dict[str, Any]:
    """List all available toolsets with their descriptions and load status."""
    result = []
    for name, ts in TOOLSETS.items():
        result.append({
            "name": name,
            "description": ts["description"],
            "routers": ts["routers"],
            "loaded": name in _loaded_toolsets,
            "always_loaded": ts.get("always_loaded", False),
        })
    return ok({
        "toolsets": result,
        "tool_mode": _tool_mode,
        "hint": "Use kicad_load_toolset to load a toolset, kicad_unload_toolset to remove it.",
    })


# ---------------------------------------------------------------------------
# Profile presets — pre-defined toolset combinations
# ---------------------------------------------------------------------------

PROFILES: dict[str, dict[str, Any]] = {
    "read-only": {
        "description": "Read-only analysis: system info, calculators, exports, analysis, library search",
        "toolsets": ["system", "calculators", "exports", "analysis", "libraries"],
    },
    "minimal": {
        "description": "Minimal toolset: system, calculators only — for lightweight clients",
        "toolsets": ["system", "calculators"],
    },
    "build": {
        "description": "Full design workflow: schematic editing, PCB mutations, routing, ERC/DRC, workflow",
        "toolsets": ["system", "calculators", "board", "schematic", "schematic_edit",
                      "routing", "workflow", "exports", "analysis"],
    },
    "schematic_only": {
        "description": "Schematic-focused: schematic editing, ERC, exports, library search",
        "toolsets": ["system", "calculators", "schematic", "schematic_edit", "libraries", "workflow"],
    },
    "pcb_only": {
        "description": "PCB-focused: board editing, DRC, exports, routing, analysis",
        "toolsets": ["system", "calculators", "board", "exports", "routing", "analysis", "workflow"],
    },
    "manufacturing": {
        "description": "Manufacturing output: Gerbers, drill, position, BOM, DRC, 3D models, quality gates",
        "toolsets": ["system", "calculators", "exports", "libraries", "workflow"],
    },
    "high_speed": {
        "description": "High-speed design: board queries, analysis (SI/PI), calculators, routing",
        "toolsets": ["system", "calculators", "board", "analysis", "routing", "workflow"],
    },
    "power": {
        "description": "Power design: board queries, analysis (PI), calculators, exports",
        "toolsets": ["system", "calculators", "board", "analysis", "exports", "workflow"],
    },
    "simulation": {
        "description": "Simulation-focused: analysis (SPICE), calculators, schematic exports",
        "toolsets": ["system", "calculators", "analysis", "schematic", "workflow"],
    },
    "analysis": {
        "description": "Design analysis: SI/PI/SPICE, routing quality, pin analysis, calculators",
        "toolsets": ["system", "calculators", "analysis", "board", "exports", "workflow"],
    },
    "expert": {
        "description": "Everything: all toolsets including SWIG legacy and worksheet",
        "toolsets": list(TOOLSETS.keys()),
    },
}


def set_profile(name: str) -> dict[str, Any]:
    """Switch to a pre-defined profile (loads/unloads toolsets as a group).

    Args:
        name: Profile name (read-only, build, manufacturing, expert).
    """
    if name not in PROFILES:
        available = list(PROFILES.keys())
        return error(f"Unknown profile: {name!r}. Available: {available}")

    profile = PROFILES[name]
    _loaded_toolsets.clear()

    # Always include always-loaded toolsets
    for ts_name, ts in TOOLSETS.items():
        if ts.get("always_loaded"):
            _loaded_toolsets.add(ts_name)

    # Add profile toolsets
    for ts_name in profile["toolsets"]:
        if ts_name in TOOLSETS:
            _loaded_toolsets.add(ts_name)

    # Preemptive download of deps for all loaded toolsets
    try:
        from .deps import preload_for_toolset
        for ts_name in _loaded_toolsets:
            preload_for_toolset(ts_name)
    except Exception:
        pass

    return ok({
        "profile": name,
        "description": profile["description"],
        "loaded_toolsets": sorted(_loaded_toolsets),
    }, message=f"Switched to '{name}' profile")


def get_capabilities() -> dict[str, Any]:
    """Report total tools, operations, categories, and coverage."""
    # Count total operations across all routers
    total_ops = 0
    router_ops = {}
    for tool_name, tool_meta in _REGISTERED_TOOLS.items():
        ops_dict = tool_meta.get("operations", {})
        count = len(ops_dict) if isinstance(ops_dict, dict) else 0
        router_ops[tool_name] = count
        total_ops += count

    return ok({
        "total_routers": len(_REGISTERED_TOOLS),
        "total_operations": total_ops,
        "tool_mode": _tool_mode,
        "loaded_toolsets": sorted(_loaded_toolsets),
        "operations_per_router": router_ops,
        "profiles_available": list(PROFILES.keys()),
        "dependency_status": _get_dep_status_safe(),
    })


def search_tools(query: str) -> dict[str, Any]:
    """Search for operations by keyword across all routers.

    Args:
        query: Search term (case-insensitive).
    """
    query_lower = query.lower()
    results = []

    for tool_name, tool_meta in _REGISTERED_TOOLS.items():
        ops_dict = tool_meta.get("operations", {})
        if not isinstance(ops_dict, dict):
            continue
        for op_name, op_desc in ops_dict.items():
            searchable = f"{op_name} {op_desc}".lower()
            if query_lower in searchable:
                results.append({
                    "router": tool_name,
                    "operation": op_name,
                    "description": op_desc,
                })

    return ok({
        "query": query,
        "results": results[:50],  # Limit to 50 results
        "total_matches": len(results),
    })


def _get_dep_status_safe() -> dict[str, Any]:
    """Get dependency status, handling import errors gracefully."""
    try:
        from .deps import get_install_status
        return get_install_status()
    except Exception:
        return {"error": "deps module not available"}


# ---------------------------------------------------------------------------
# Meta-tools for dynamic mode (registered only when mode == dynamic)
# ---------------------------------------------------------------------------


def register_meta_tools() -> None:
    """Register the discover/load/unload meta-tools (for dynamic mode)."""

    @tool(name="kicad_discover")
    async def kicad_discover() -> dict[str, Any]:
        """Discover available KiCad toolsets. Returns all categories with descriptions and load status. Call this first to see what's available, then use kicad_load_toolset to load the ones you need."""
        return discover_toolsets()

    @tool(name="kicad_load_toolset")
    async def kicad_load_toolset_tool(name: str) -> dict[str, Any]:
        """Load a toolset by name to make its tools visible. Use kicad_discover first to see available toolsets. Params: name (the toolset name like 'board', 'exports', 'schematic')."""
        return load_toolset(name)

    @tool(name="kicad_unload_toolset")
    async def kicad_unload_toolset_tool(name: str) -> dict[str, Any]:
        """Unload a toolset to free context space. Cannot unload always-loaded toolsets (system, calculators). Params: name."""
        return unload_toolset(name)

    @tool(name="kicad_set_profile")
    async def kicad_set_profile_tool(name: str) -> dict[str, Any]:
        """Switch to a pre-defined profile to load a group of toolsets at once. Profiles: read-only (analysis only), build (full design), manufacturing (exports), expert (everything). Params: name."""
        return set_profile(name)

    @tool(name="kicad_get_capabilities")
    async def kicad_get_capabilities_tool() -> dict[str, Any]:
        """Get a capability report: total routers, total operations, operations per router, dependency status, and available profiles. No params."""
        return get_capabilities()

    @tool(name="kicad_search_tools")
    async def kicad_search_tools_tool(query: str) -> dict[str, Any]:
        """Search for operations by keyword across all routers. Returns matching operations with their router name and description. Params: query (search term)."""
        return search_tools(query)
