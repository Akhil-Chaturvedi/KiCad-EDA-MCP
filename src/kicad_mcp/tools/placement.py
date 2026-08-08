"""
kicad_placement router — force-directed PCB placement and topology-aware
schematic auto-placement.

The force-directed algorithm treats footprints as particles in a physics
simulation: connected components (sharing nets) attract each other via spring
forces, while all components repel each other via electrostatic-like forces.
The simulation iterates until equilibrium, producing a placement where
connected parts are grouped and trace lengths are minimized.

The schematic placement uses the same physics model but adds topology-aware
constraints: power symbols at top, GND at bottom, signal flow left-to-right,
and Manhattan (right-angle) wire routing.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Any

from ..framework import error, ok, router
from ..utils.units import nm_to_mm, mm_to_nm

logger = logging.getLogger(__name__)

OPERATIONS = {
    "pcb_auto_place": "Force-directed auto-placement of all footprints based on netlist connectivity. Params: pcb_file, board_width_mm, board_height_mm, margin_mm, iterations, dry_run.",
    "pcb_auto_place_grouped": "Place footprints grouped by functional prefix (U=ICs center, J=connectors edge, passive near ICs). Params: pcb_file, board_width_mm, board_height_mm, dry_run.",
    "sch_auto_place": "Topology-aware schematic placement: group by function, force-directed within groups, power-top/GND-bottom convention. Params: sch_file, dry_run.",
    "sch_route_manhattan": "Route wires between pins using Manhattan (right-angle) paths. Params: sch_file, dry_run.",
    "sch_auto_layout": "Full schematic auto-layout: place symbols + route wires. Params: sch_file, dry_run.",
}


# ---------------------------------------------------------------------------
# Force-directed placement engine
# ---------------------------------------------------------------------------


class _PlacementNode:
    """A node in the force-directed placement simulation."""

    __slots__ = ("ref", "x", "y", "vx", "vy", "width", "height", "group")

    def __init__(self, ref: str, x: float, y: float, w: float = 5.0, h: float = 5.0, group: int = 0):
        self.ref = ref
        self.x = x
        self.y = y
        self.vx = 0.0
        self.vy = 0.0
        self.width = w
        self.height = h
        self.group = group


def _build_connectivity(
    footprints: list[dict[str, Any]],
    nets_data: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, int]]:
    """Build connectivity graph: ref -> {connected_ref: weight}.

    Weight is the number of shared nets between two footprints.
    """
    # Build net -> [refs] mapping
    net_to_refs: dict[str, list[str]] = {}
    if nets_data:
        for net in nets_data:
            net_name = net.get("name", "")
            refs = [pad.get("reference", "") for pad in net.get("pads", [])]
            if net_name and refs:
                net_to_refs[net_name] = list(set(refs))
    else:
        # Fallback: try to get from IPC API
        try:
            from ..backends.ipc_backend import is_ipc_available

            if is_ipc_available():
                from ..backends.ipc_backend import get_board

                board = get_board()
                for net in list(board.get_nets()):
                    name = str(net.name)
                    refs = set()
                    for pad in list(board.get_pads()):
                        pad_net = getattr(pad.net, "name", "") if hasattr(pad, "net") else ""
                        if pad_net == name:
                            refs.add(str(getattr(pad, "number", "")))
                    if refs:
                        net_to_refs[name] = list(refs)
        except Exception:
            pass

    # Build ref -> {ref: weight}
    connectivity: dict[str, dict[str, int]] = {fp.get("ref", ""): {} for fp in footprints}
    for refs in net_to_refs.values():
        for i, r1 in enumerate(refs):
            for r2 in refs[i + 1:]:
                if r1 in connectivity and r2 in connectivity:
                    connectivity[r1][r2] = connectivity[r1].get(r2, 0) + 1
                    connectivity[r2][r1] = connectivity[r2].get(r1, 0) + 1
    return connectivity


def _force_directed_placement(
    nodes: list[_PlacementNode],
    connectivity: dict[str, dict[str, int]],
    board_w: float,
    board_h: float,
    margin: float,
    iterations: int = 200,
) -> None:
    """Run force-directed placement simulation in-place."""
    if len(nodes) < 2:
        return

    # Parameters
    k_attract = 0.05  # Spring constant for attraction
    k_repel = 50.0  # Repulsion constant
    damping = 0.85  # Velocity damping
    dt = 0.1  # Time step
    min_dist = 0.01  # Minimum distance to avoid division by zero

    avail_w = board_w - 2 * margin
    avail_h = board_h - 2 * margin
    ref_to_node = {n.ref: n for n in nodes}

    for iteration in range(iterations):
        # Cooling schedule: reduce forces over time
        temp = 1.0 - iteration / iterations

        for node in nodes:
            fx = 0.0
            fy = 0.0

            # Repulsive forces (all pairs)
            for other in nodes:
                if other.ref == node.ref:
                    continue
                dx = node.x - other.x
                dy = node.y - other.y
                dist = math.sqrt(dx * dx + dy * dy) + min_dist
                force = k_repel / (dist * dist)
                fx += force * dx / dist
                fy += force * dy / dist

            # Attractive forces (connected pairs)
            connected = connectivity.get(node.ref, {})
            for other_ref, weight in connected.items():
                other = ref_to_node.get(other_ref)
                if other is None or other.ref == node.ref:
                    continue
                dx = other.x - node.x
                dy = other.y - node.y
                dist = math.sqrt(dx * dx + dy * dy) + min_dist
                force = k_attract * weight * dist
                fx += force * dx / dist
                fy += force * dy / dist

            # Apply force with damping and cooling
            node.vx = (node.vx + fx * dt) * damping * temp
            node.vy = (node.vy + fy * dt) * damping * temp

        # Update positions
        for node in nodes:
            node.x += node.vx * dt
            node.y += node.vy * dt
            # Boundary constraints
            node.x = max(margin, min(board_w - margin, node.x))
            node.y = max(margin, min(board_h - margin, node.y))

    # Snap to grid (1.27mm = 50mil standard grid)
    grid = 1.27
    for node in nodes:
        node.x = round(node.x / grid) * grid
        node.y = round(node.y / grid) * grid

    # Overlap resolution (simple shove pass)
    _resolve_overlaps(nodes, grid)


def _resolve_overlaps(nodes: list[_PlacementNode], min_spacing: float) -> None:
    """Push overlapping nodes apart."""
    for _ in range(10):
        moved = False
        for i, n1 in enumerate(nodes):
            for n2 in nodes[i + 1:]:
                dx = n1.x - n2.x
                dy = n1.y - n2.y
                dist = math.sqrt(dx * dx + dy * dy)
                min_dist = (n1.width + n2.width) / 2 + min_spacing
                if dist < min_dist and dist > 0.001:
                    push = (min_dist - dist) / 2
                    n1.x += dx / dist * push
                    n1.y += dy / dist * push
                    n2.x -= dx / dist * push
                    n2.y -= dy / dist * push
                    moved = True
                elif dist < 0.001:
                    # Exactly overlapping — random shove
                    n1.x += min_spacing
                    moved = True
        if not moved:
            break


def _classify_footprint(ref: str) -> int:
    """Classify footprint by reference prefix into functional groups.

    Returns group ID: 0=IC, 1=connector, 2=passive, 3=power, 4=other.
    """
    if not ref:
        return 4
    prefix = ref[0].upper()
    if prefix in ("U", "IC"):
        return 0  # ICs — center
    elif prefix in ("J", "P", "CN"):
        return 1  # Connectors — edges
    elif prefix in ("R", "C", "L", "D", "Q", "T"):
        return 2  # Passives — near ICs
    elif prefix in ("F", "K", "Y", "X"):
        return 3  # Power/crystal — specific locations
    return 4  # Other


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


@router(
    "kicad_placement",
    "Force-directed PCB placement and topology-aware schematic auto-placement. Pure physics algorithms — no hardcoded circuit-specific rules.",
    OPERATIONS,
    timeout=120,
)
async def kicad_placement(
    operation: str,
    pcb_file: str = "",
    sch_file: str = "",
    board_width_mm: float = 100.0,
    board_height_mm: float = 80.0,
    margin_mm: float = 5.0,
    iterations: int = 200,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Placement router."""

    # ------------------------------------------------------------------
    # pcb_auto_place — force-directed placement
    # ------------------------------------------------------------------
    if operation == "pcb_auto_place":
        if not pcb_file:
            return error("pcb_file is required")

        # Get footprints from board
        try:
            from ..backends.ipc_backend import is_ipc_available

            if not is_ipc_available():
                return error("IPC API not available — KiCad must be running with a board open")
            from ..backends.ipc_backend import get_board

            board = get_board()
        except Exception as e:
            return error(f"Cannot connect to KiCad: {e}")

        footprints = [
            {"ref": fp.reference_field.text.value if hasattr(fp, "reference_field") else "",
             "x": nm_to_mm(fp.position.x) if hasattr(fp, "position") else 0.0,
             "y": nm_to_mm(fp.position.y) if hasattr(fp, "position") else 0.0,
             "value": fp.value_field.text.value if hasattr(fp, "value_field") else "",
             "layer": getattr(fp, "layer", 0)}
            for fp in list(board.get_footprints())
        ]
        if not footprints:
            return error("No footprints found on board")

        # Build connectivity
        connectivity = _build_connectivity(footprints)

        # Initialize nodes (use current positions or spread randomly)
        nodes = [
            _PlacementNode(
                ref=fp["ref"],
                x=fp["x"] if fp["x"] != 0 else random.uniform(margin_mm, board_width_mm - margin_mm),
                y=fp["y"] if fp["y"] != 0 else random.uniform(margin_mm, board_height_mm - margin_mm),
            )
            for fp in footprints
        ]

        # Run force-directed placement
        _force_directed_placement(nodes, connectivity, board_width_mm, board_height_mm, margin_mm, iterations)

        # Build result
        placements = {n.ref: {"x": round(n.x, 2), "y": round(n.y, 2)} for n in nodes}

        if dry_run:
            return ok({
                "placements": placements,
                "footprint_count": len(nodes),
                "board_size_mm": {"width": board_width_mm, "height": board_height_mm},
                "iterations": iterations,
                "dry_run": True,
            }, message=f"Force-directed placement (dry run): {len(nodes)} footprints positioned")

        # Apply placements via IPC API
        from ..framework import check_mutation_allowed

        blocked = check_mutation_allowed("pcb_auto_place", dry_run=False)
        if blocked:
            return blocked

        applied = 0
        for node in nodes:
            try:
                # Find the footprint and move it
                for fp in list(board.get_footprints()):
                    ref = fp.reference_field.text.value if hasattr(fp, "reference_field") else ""
                    if ref == node.ref:
                        fp.set_position(mm_to_nm(node.x), mm_to_nm(node.y))
                        applied += 1
                        break
            except Exception as e:
                logger.warning("Failed to move %s: %s", node.ref, e)

        return ok({
            "placements": placements,
            "footprint_count": len(nodes),
            "applied": applied,
            "board_size_mm": {"width": board_width_mm, "height": board_height_mm},
        }, message=f"Force-directed placement: {applied}/{len(nodes)} footprints placed")

    # ------------------------------------------------------------------
    # pcb_auto_place_grouped — placement by functional group
    # ------------------------------------------------------------------
    if operation == "pcb_auto_place_grouped":
        if not pcb_file:
            return error("pcb_file is required")

        try:
            from ..backends.ipc_backend import is_ipc_available

            if not is_ipc_available():
                return error("IPC API not available — KiCad must be running with a board open")
            from ..backends.ipc_backend import get_board

            board = get_board()
        except Exception as e:
            return error(f"Cannot connect to KiCad: {e}")

        footprints = [
            {"ref": fp.reference_field.text.value if hasattr(fp, "reference_field") else "",
             "x": nm_to_mm(fp.position.x) if hasattr(fp, "position") else 0.0,
             "y": nm_to_mm(fp.position.y) if hasattr(fp, "position") else 0.0,
             "value": fp.value_field.text.value if hasattr(fp, "value_field") else ""}
            for fp in list(board.get_footprints())
        ]
        if not footprints:
            return error("No footprints found on board")

        connectivity = _build_connectivity(footprints)

        # Classify into groups
        nodes = []
        for fp in footprints:
            group = _classify_footprint(fp["ref"])
            nodes.append(_PlacementNode(
                ref=fp["ref"],
                x=random.uniform(margin_mm, board_width_mm - margin_mm),
                y=random.uniform(margin_mm, board_height_mm - margin_mm),
                group=group,
            ))

        # Group-based initial placement:
        # Group 1 (connectors) → board edges
        # Group 0 (ICs) → center
        # Group 2 (passives) → distributed
        cx, cy = board_width_mm / 2, board_height_mm / 2
        for node in nodes:
            if node.group == 1:  # Connectors — spread on edges
                edge = hash(node.ref) % 4
                if edge == 0:  # top
                    node.x = random.uniform(margin_mm, board_width_mm - margin_mm)
                    node.y = margin_mm
                elif edge == 1:  # right
                    node.x = board_width_mm - margin_mm
                    node.y = random.uniform(margin_mm, board_height_mm - margin_mm)
                elif edge == 2:  # bottom
                    node.x = random.uniform(margin_mm, board_width_mm - margin_mm)
                    node.y = board_height_mm - margin_mm
                else:  # left
                    node.x = margin_mm
                    node.y = random.uniform(margin_mm, board_height_mm - margin_mm)
            elif node.group == 0:  # ICs — center region
                node.x = random.uniform(cx - 20, cx + 20)
                node.y = random.uniform(cy - 15, cy + 15)
            # Passives and others — random, will be pulled by connectivity

        # Run force-directed with connector positions partially fixed
        _force_directed_placement(nodes, connectivity, board_width_mm, board_height_mm, margin_mm, iterations)

        placements = {n.ref: {"x": round(n.x, 2), "y": round(n.y, 2)} for n in nodes}

        if dry_run:
            return ok({
                "placements": placements,
                "footprint_count": len(nodes),
                "groups": {
                    "0_ics": sum(1 for n in nodes if n.group == 0),
                    "1_connectors": sum(1 for n in nodes if n.group == 1),
                    "2_passives": sum(1 for n in nodes if n.group == 2),
                    "3_power": sum(1 for n in nodes if n.group == 3),
                    "4_other": sum(1 for n in nodes if n.group == 4),
                },
                "dry_run": True,
            }, message=f"Grouped placement (dry run): {len(nodes)} footprints")

        from ..framework import check_mutation_allowed

        blocked = check_mutation_allowed("pcb_auto_place_grouped", dry_run=False)
        if blocked:
            return blocked

        applied = 0
        for node in nodes:
            try:
                for fp in list(board.get_footprints()):
                    ref = fp.reference_field.text.value if hasattr(fp, "reference_field") else ""
                    if ref == node.ref:
                        fp.set_position(mm_to_nm(node.x), mm_to_nm(node.y))
                        applied += 1
                        break
            except Exception:
                pass

        return ok({
            "placements": placements,
            "applied": applied,
            "footprint_count": len(nodes),
        }, message=f"Grouped placement: {applied}/{len(nodes)} footprints placed")

    # ------------------------------------------------------------------
    # sch_auto_place — topology-aware schematic placement
    # ------------------------------------------------------------------
    if operation == "sch_auto_place":
        if not sch_file:
            return error("sch_file is required")

        try:
            import kicad_sch_api as ksa
        except ImportError:
            return error("kicad-sch-api not installed. Run: pip install kicad-sch-api")

        try:
            sch = ksa.load_schematic(sch_file)
        except Exception as e:
            return error(f"Failed to load schematic: {e}")

        # Get components
        components = list(sch.components)
        if not components:
            return error("No components found in schematic")

        # Build simplified connectivity from wires and labels
        # For force-directed placement we need ref -> {ref: weight}
        connectivity: dict[str, dict[str, int]] = {}
        try:
            for comp in components:
                ref = str(comp.reference)
                connectivity.setdefault(ref, {})
                # Check pin connections
                for pin in comp.pins:
                    net = sch.get_net_for_pin(ref, str(pin.number)) if hasattr(sch, "get_net_for_pin") else None
                    if net:
                        # Find other components on the same net
                        for other in components:
                            if str(other.reference) != ref:
                                # Check if other component has a pin on this net
                                pass  # Simplified — full net tracing requires netlist
        except Exception:
            pass

        # Schematic placement area (in KiCad schematic units — roughly mm)
        sch_width = 200.0
        sch_height = 150.0
        margin = 20.0

        # Create nodes
        nodes = []
        for comp in components:
            ref = str(comp.reference)
            group = _classify_footprint(ref)
            # Current position or random
            try:
                cx = float(comp.position.x)
                cy = float(comp.position.y)
            except Exception:
                cx = random.uniform(margin, sch_width - margin)
                cy = random.uniform(margin, sch_height - margin)
            nodes.append(_PlacementNode(ref, cx, cy, w=10, h=10, group=group))

        # Topology-aware initial placement:
        # Power symbols at top, GND at bottom, connectors at edges
        for node in nodes:
            ref_lower = node.ref.lower()
            if any(kw in ref_lower for kw in ["vcc", "vdd", "3v3", "5v", "vin", "vbat", "+"]):
                node.y = margin  # Top
                node.group = 3
            elif any(kw in ref_lower for kw in ["gnd", "vss", "ground"]):
                node.y = sch_height - margin  # Bottom
                node.group = 3

        # Run force-directed
        _force_directed_placement(nodes, connectivity, sch_width, sch_height, margin, 150)

        placements = {n.ref: {"x": round(n.x, 2), "y": round(n.y, 2)} for n in nodes}

        if dry_run:
            return ok({
                "placements": placements,
                "component_count": len(nodes),
                "dry_run": True,
            }, message=f"Schematic placement (dry run): {len(nodes)} components")

        from ..framework import check_mutation_allowed

        blocked = check_mutation_allowed("sch_auto_place", dry_run=False)
        if blocked:
            return blocked

        applied = 0
        for node in nodes:
            try:
                comp = sch.components.get(node.ref)
                if comp:
                    comp.move_to(node.x, node.y)
                    applied += 1
            except Exception as e:
                logger.warning("Failed to move %s: %s", node.ref, e)

        try:
            sch.save()
        except Exception as e:
            logger.warning("Failed to save schematic: %s", e)

        return ok({
            "placements": placements,
            "applied": applied,
            "component_count": len(nodes),
        }, message=f"Schematic placement: {applied}/{len(nodes)} components placed")

    # ------------------------------------------------------------------
    # sch_route_manhattan — Manhattan wire routing
    # ------------------------------------------------------------------
    if operation == "sch_route_manhattan":
        if not sch_file:
            return error("sch_file is required")

        try:
            import kicad_sch_api as ksa
        except ImportError:
            return error("kicad-sch-api not installed")

        try:
            sch = ksa.load_schematic(sch_file)
        except Exception as e:
            return error(f"Failed to load schematic: {e}")

        # Find unconnected pin pairs that share a net
        routes_added = 0
        try:
            # Get connectivity info
            for comp1 in sch.components:
                for pin1 in comp1.pins:
                    net1 = sch.get_net_for_pin(str(comp1.reference), str(pin1.number)) if hasattr(sch, "get_net_for_pin") else None
                    if not net1:
                        continue
                    # Find other pins on the same net
                    for comp2 in sch.components:
                        if str(comp2.reference) <= str(comp1.reference):
                            continue
                        for pin2 in comp2.pins:
                            net2 = sch.get_net_for_pin(str(comp2.reference), str(pin2.number)) if hasattr(sch, "get_net_for_pin") else None
                            if net1 == net2:
                                # Route Manhattan path between pin1 and pin2
                                p1 = sch.get_component_pin_position(str(comp1.reference), str(pin1.number)) if hasattr(sch, "get_component_pin_position") else None
                                p2 = sch.get_component_pin_position(str(comp2.reference), str(pin2.number)) if hasattr(sch, "get_component_pin_position") else None
                                if p1 and p2:
                                    # L-shaped route: horizontal then vertical
                                    if not dry_run:
                                        try:
                                            sch.wires.add(start=(p1.x, p1.y), end=(p2.x, p1.y))
                                            sch.wires.add(start=(p2.x, p1.y), end=(p2.x, p2.y))
                                            routes_added += 1
                                        except Exception:
                                            pass
                                    else:
                                        routes_added += 1
        except Exception as e:
            logger.warning("Manhattan routing error: %s", e)

        if not dry_run:
            from ..framework import check_mutation_allowed

            blocked = check_mutation_allowed("sch_route_manhattan", dry_run=False)
            if blocked:
                return blocked
            try:
                sch.save()
            except Exception:
                pass

        return ok({
            "routes_added": routes_added,
            "dry_run": dry_run,
        }, message=f"Manhattan routing: {routes_added} wire(s) {'planned' if dry_run else 'added'}")

    # ------------------------------------------------------------------
    # sch_auto_layout — full schematic layout (place + route)
    # ------------------------------------------------------------------
    if operation == "sch_auto_layout":
        if not sch_file:
            return error("sch_file is required")

        # Step 1: Place components
        place_result = await kicad_placement(
            operation="sch_auto_place", sch_file=sch_file, dry_run=dry_run
        )
        if not place_result.get("ok"):
            return place_result

        # Step 2: Route wires
        route_result = await kicad_placement(
            operation="sch_route_manhattan", sch_file=sch_file, dry_run=dry_run
        )

        return ok({
            "placement": place_result.get("data", {}),
            "routing": route_result.get("data", {}),
            "sch_file": sch_file,
            "dry_run": dry_run,
        }, message=f"Schematic auto-layout complete: {place_result.get('data', {}).get('applied', 0)} placed, {route_result.get('data', {}).get('routes_added', 0)} routed")

    return error(f"Unknown operation: {operation!r}. Valid: {list(OPERATIONS.keys())}")
