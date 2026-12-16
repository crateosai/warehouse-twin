"""The shuttle module's own geometry: racks, lifts, the tote loop, stations, decant.

Pure functions of a plan, which ``facility`` builds from a site profile. Nothing here knows
the building: a plan is the module's floor (aisle centreline to aisle centreline, storage
front to storage back) and five counts, and everything else follows by rule. The generator's
flow and the app's renderer both read the same plan, so a tote is drawn where the simulation
put it.

Dimensions are assumed from public data sheets for tote shuttle systems: a 600 x 400 mm tote
stored two deep either side of a shuttle aisle, one shuttle a level, a lift pair at the front
of each aisle, and a conveyor loop between the lifts and the goods-to-person stations.
Heights are a tote's base, metres.
"""

from __future__ import annotations

import heapq
import math
#: Two double-deep racks and the shuttle aisle between them.
AISLE_PITCH = 3.5
#: The structure stands this far inside the module's west aisle centreline.
SIDE_CLEAR = 2.05
#: A tote's centre off the aisle centreline: the front position, and the one behind it.
DEPTH_DX = (0.775, 1.425)
#: Positions along an aisle, and levels up it.
POS_PITCH = 0.5
LEVEL_Y0 = 0.60
LEVEL_PITCH = 0.48
#: A tote: across the rack, its height, and along the aisle.
TOTE = (0.6, 0.32, 0.4)
#: Depths into the module from the storage front. The takeaway belt, where a station's
#: operator stands, the counter the cartons stand on, the port the source tote is presented
#: at, the loop's two runs, the lifts, the level buffers, and the first rack position's edge.
FRONT = {
    "belt": 0.4, "stand": 1.8, "counter": 2.6, "port": 2.8, "south": 5.6, "north": 6.6,
    "lift": 8.6, "buffer": 9.35, "rack": 9.7,
}
#: Tote conveyor: its top, and its width.
CONV_Y = 0.75
CONV_W = 0.5
#: A lift stands this far off its aisle's centreline: out to the west, in to the east.
LIFT_DX = 0.775
#: Totes queue this far apart on a station's in-feed or a decant siding.
QUEUE_PITCH = 0.65
QUEUE_PLACES = 3
#: A station's tote legs stand this far either side of its port.
LEG_DX = 0.35
#: The four carton positions on a station's counter, off its centre, and the counter's top.
CARTON_DX = (-1.35, -0.85, 0.85, 1.35)
COUNTER_Y = 0.85
#: Decant, east of the structure: the trunk north, the trunk back south, the sidings the
#: work positions stand on, where the operator stands, where the pallet stands, and where
#: the truck that brought it stops. All off the structure's east face.
DECANT_DX = {"north": 2.4, "south": 3.6, "siding": 4.4, "stand": 5.4, "pallet": 6.7, "truck": 8.5}
#: The first decant station's depth into the module, and the pitch to the next.
DECANT_Z0 = 16.0
DECANT_PITCH = 8.0
#: A lift's in-feed spur holds this many totes, the lift itself not among them.
SPUR_PLACES = 2
#: Totes on a belt that never stops keep this far apart, centre to centre: a tote, and the
#: gap a right-angle transfer needs to take one off or set one on between two others.
BELT_PITCH = 1.0
#: How many totes stand on a lift's out-feed spur, a station's out leg, and the line that
#: brings decant's totes back to the loop.
OUT_SPUR_PLACES = 2
OUT_LEG_PLACES = 3
RETURN_PLACES = 3


class PlanError(ValueError):
    """A shuttle module that does not fit its floor."""


def plan(x0: float, x1: float, z0: float, z1: float, *, aisles: int, levels: int, positions: int,
         stations: int, decant: int) -> dict:
    """Everything about the module that follows from its floor and its counts."""
    sx0 = x0 + SIDE_CLEAR
    sx1 = sx0 + AISLE_PITCH * aisles
    rack_z0 = z0 + FRONT["rack"]
    rack_z1 = rack_z0 + POS_PITCH * positions
    east = sx1 + DECANT_DX["truck"]
    if rack_z1 > z1 + 1e-6:
        raise PlanError(f"{positions} positions a side run to z {rack_z1:.1f}, past the storage's {z1:.1f}")
    if decant and east + 4.0 > x1:
        raise PlanError(f"{aisles} shuttle aisles leave no room east of them for decant and its trucks")
    if not 1 <= stations <= aisles:
        raise PlanError(f"a module of {aisles} aisles has 1 to {aisles} stations, not {stations}")
    if LEVEL_Y0 + LEVEL_PITCH * (levels - 1) + TOTE[1] > 11.0:
        raise PlanError(f"{levels} levels do not fit under the roof")
    top = z0 + DECANT_Z0 + DECANT_PITCH * (decant - 1) + 3.4 if decant else rack_z0
    if decant and top > rack_z1:
        raise PlanError(f"{decant} decant stations run past the back of the racks")
    aisle_xs = [round(sx0 + AISLE_PITCH * (k + 0.5), 3) for k in range(aisles)]
    # Stations stand in front of the aisles nearest the middle, one to an aisle.
    mid = (aisles - 1) / 2
    fronted = sorted(sorted(range(aisles), key=lambda k: (abs(k - mid), k))[:stations])
    return {
        "x0": x0, "x1": x1, "z0": z0, "z1": z1,
        "aisles": aisles, "levels": levels, "positions": positions, "depths": 2,
        "structure": (sx0, sx1, rack_z0, rack_z1),
        "aisle_xs": aisle_xs,
        "station_xs": [aisle_xs[k] for k in fronted],
        "decant_zs": [round(z0 + DECANT_Z0 + DECANT_PITCH * j, 3) for j in range(decant)],
        "decant_top": top,
        "z": {name: round(z0 + dz, 3) for name, dz in FRONT.items()},
        "loop_x": (round(sx0 + 0.4, 3), round(sx1 + 0.8, 3)),
        "decant_x": {name: round(sx1 + dx, 3) for name, dx in DECANT_DX.items()},
    }


# -- storage positions -------------------------------------------------------------------


def position_count(g: dict) -> int:
    return g["aisles"] * 2 * g["levels"] * g["positions"] * g["depths"]


def position_index(g: dict, aisle: int, side: int, level: int, pos: int, depth: int) -> int:
    return (((aisle * 2 + side) * g["levels"] + level) * g["positions"] + pos) * 2 + depth


def position_of(g: dict, index: int) -> tuple[int, int, int, int, int]:
    """(aisle, side, level, position, depth) of a position index. Side 0 is west; depth 0 is
    the front position, on the aisle."""
    index, depth = divmod(index, 2)
    index, pos = divmod(index, g["positions"])
    index, level = divmod(index, g["levels"])
    aisle, side = divmod(index, 2)
    return aisle, side, level, pos, depth


def level_y(level: int) -> float:
    return round(LEVEL_Y0 + LEVEL_PITCH * level, 3)


def position_z(g: dict, pos: int) -> float:
    return round(g["structure"][2] + POS_PITCH * (pos + 0.5), 3)


def position_xyz(g: dict, index: int) -> tuple[float, float, float]:
    aisle, side, level, pos, depth = position_of(g, index)
    sign = -1.0 if side == 0 else 1.0
    return (round(g["aisle_xs"][aisle] + sign * DEPTH_DX[depth], 3), level_y(level), position_z(g, pos))


def shuttle_run(g: dict, pos: int) -> float:
    """How far a shuttle travels from the front of its aisle to a position."""
    return round(position_z(g, pos) - g["z"]["buffer"], 3)


def lift_rise(level: int) -> float:
    return round(abs(level_y(level) - CONV_Y), 3)


def travel_ms(distance: float, speed: float, accel: float) -> int:
    """A machine's time over a run from rest to rest: up to speed, along, and down again."""
    if distance <= 0:
        return 0
    if distance < speed * speed / accel:
        return int(round(2000.0 * math.sqrt(distance / accel)))
    return int(round(1000.0 * (distance / speed + speed / accel)))


# -- the tote conveyors as a one-way network ---------------------------------------------------


def lift_x(g: dict, aisle: int, kind: str) -> float:
    return round(g["aisle_xs"][aisle] + (-LIFT_DX if kind == "out" else LIFT_DX), 3)


def station_points(g: dict, station: int) -> dict:
    """A station's points: where its operator stands, the port, its tote legs' feet, its
    in-feed places nearest the port first, and its carton positions."""
    x, z = g["station_xs"][station], g["z"]
    return {
        "x": x,
        "stand": (x, z["stand"]),
        "port": (x, z["port"]),
        "in": (round(x + LEG_DX, 3), z["port"]),
        "out": (round(x - LEG_DX, 3), z["port"]),
        "queue": [(round(x + LEG_DX, 3), round(z["port"] + QUEUE_PITCH * (q + 1), 3)) for q in range(QUEUE_PLACES)],
        "cartons": [(round(x + dx, 3), z["counter"]) for dx in CARTON_DX],
    }


def decant_points(g: dict, station: int) -> dict:
    """A decant station's points: its work position on the siding, the places empty totes
    wait at behind it, where its operator stands, its pallet, and where the truck stops."""
    z, d = g["decant_zs"][station], g["decant_x"]
    return {
        "z": z,
        "work": (d["siding"], z),
        "queue": [(d["siding"], round(z + QUEUE_PITCH * (q + 1), 3)) for q in range(QUEUE_PLACES)],
        "stand": (d["stand"], z),
        "pallet": (d["pallet"], z),
        "truck": (d["truck"], z),
    }


def network(g: dict) -> tuple[dict[str, tuple[float, float]], dict[str, list[str]]]:
    """The conveyors as named points and the one-way runs between them.

    A loop between the lifts and the stations: the north run carries totes east past every
    lift, the east side takes them down to the south run, which carries them west past every
    station, and the west side takes them back up. Decant hangs off the loop's north-east
    corner: a trunk north, a turn, and a trunk back south past every decant siding to the
    loop's south-east corner. Totes only ever travel one way, so no two runs cross.
    """
    z, (wx, ex) = g["z"], g["loop_x"]
    nodes: dict[str, tuple[float, float]] = {}
    edges: dict[str, list[str]] = {}

    def link(*names: str) -> None:
        for a, b in zip(names, names[1:]):
            edges.setdefault(a, []).append(b)
            edges.setdefault(b, [])

    nodes.update({"NW": (wx, z["north"]), "NE": (ex, z["north"]), "SE": (ex, z["south"]), "SW": (wx, z["south"])})
    north: list[tuple[float, str]] = []
    for k in range(g["aisles"]):
        xo, xi = lift_x(g, k, "out"), lift_x(g, k, "in")
        nodes[f"O{k}"] = (xo, z["lift"])
        nodes[f"MO{k}"] = (xo, z["north"])
        nodes[f"DI{k}"] = (xi, z["north"])
        nodes[f"I{k}"] = (xi, z["lift"])
        link(f"O{k}", f"MO{k}")
        link(f"DI{k}", f"I{k}")
        north += [(xo, f"MO{k}"), (xi, f"DI{k}")]
    link("NW", *(name for _, name in sorted(north)), "NE", "SE")
    south: list[tuple[float, str]] = []
    for j in range(len(g["station_xs"])):
        p = station_points(g, j)
        nodes[f"DS{j}"] = (p["in"][0], z["south"])
        nodes[f"Q{j}"] = p["in"]
        nodes[f"P{j}"] = p["port"]
        nodes[f"X{j}"] = p["out"]
        nodes[f"MS{j}"] = (p["out"][0], z["south"])
        link(f"DS{j}", f"Q{j}", f"P{j}", f"X{j}", f"MS{j}")
        south += [(p["in"][0], f"DS{j}"), (p["out"][0], f"MS{j}")]
    link("SE", *(name for _, name in sorted(south, reverse=True)), "SW", "NW")
    if g["decant_zs"]:
        d = g["decant_x"]
        nodes.update({
            "BN": (d["north"], z["north"]), "TN": (d["north"], g["decant_top"]),
            "TS": (d["south"], g["decant_top"]), "BS": (d["south"], z["south"]),
        })
        trunk: list[tuple[float, str]] = []
        for j, zj in enumerate(g["decant_zs"]):
            tail = round(zj + QUEUE_PITCH * (QUEUE_PLACES + 1), 3)
            foot = round(zj - QUEUE_PITCH, 3)
            nodes[f"DD{j}"] = (d["south"], tail)
            nodes[f"E{j}"] = (d["siding"], tail)
            nodes[f"W{j}"] = (d["siding"], zj)
            nodes[f"F{j}"] = (d["siding"], foot)
            nodes[f"MD{j}"] = (d["south"], foot)
            link(f"DD{j}", f"E{j}", f"W{j}", f"F{j}", f"MD{j}")
            trunk += [(tail, f"DD{j}"), (foot, f"MD{j}")]
        link("NE", "BN", "TN", "TS", *(name for _, name in sorted(trunk, reverse=True)), "BS", "SE")
    return nodes, edges


_ROUTES: dict[tuple, list[tuple[float, float]]] = {}
_BELTS: dict[tuple, dict] = {}


def _signature(g: dict) -> tuple:
    return (g["x0"], g["x1"], g["z0"], g["z1"], g["aisles"], len(g["station_xs"]), len(g["decant_zs"]))


def _span(a: tuple[float, float], b: tuple[float, float]) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def ring(g: dict) -> dict:
    """The loop as one closed run from its north-west corner, the way totes travel it: its
    length, how far round each corner is, and how far round every named point on it is."""
    key = ("ring", *_signature(g))
    if key not in _BELTS:
        z, (wx, ex) = g["z"], g["loop_x"]
        run, side = ex - wx, z["north"] - z["south"]
        nodes, _ = network(g)
        at: dict[str, float] = {}
        for name, (x, zz) in nodes.items():
            if zz == z["north"] and wx <= x <= ex:
                at[name] = round(x - wx, 3)
            elif zz == z["south"] and wx <= x <= ex:
                at[name] = round(run + side + ex - x, 3)
        _BELTS[key] = {
            "length": round(2 * (run + side), 3),
            "corners": [
                (0.0, nodes["NW"]), (round(run, 3), nodes["NE"]),
                (round(run + side, 3), nodes["SE"]), (round(2 * run + side, 3), nodes["SW"]),
            ],
            "at": at,
        }
    return _BELTS[key]


def trunk(g: dict) -> dict:
    """Decant's trunk as one open run from the loop's north-east corner to where it turns back
    toward the loop: its length, its corners, and how far along every named point on it is."""
    key = ("trunk", *_signature(g))
    if key not in _BELTS:
        nodes, _ = network(g)
        line = ["NE", "BN", "TN", "TS", "BS"]
        at: dict[str, float] = {}
        s = 0.0
        for a, b in zip(line, line[1:]):
            at[a] = round(s, 3)
            s += _span(nodes[a], nodes[b])
        at["BS"] = round(s, 3)
        for j in range(len(g["decant_zs"])):
            for name in (f"DD{j}", f"MD{j}"):
                at[name] = round(at["TS"] + nodes["TS"][1] - nodes[name][1], 3)
        _BELTS[key] = {"length": at["BS"], "corners": [(at[n], nodes[n]) for n in line], "at": at}
    return _BELTS[key]


def _belt_point(corners: list[tuple[float, tuple[float, float]]], s: float, closed: float | None) -> tuple[float, float]:
    """The floor point ``s`` along a belt given by its corners; ``closed`` is a loop's length."""
    stops = list(corners) + ([(closed, corners[0][1])] if closed else [])
    for (a, pa), (b, pb) in zip(stops, stops[1:]):
        if a <= s <= b:
            f = 0.0 if b == a else (s - a) / (b - a)
            return (round(pa[0] + (pb[0] - pa[0]) * f, 3), round(pa[1] + (pb[1] - pa[1]) * f, 3))
    raise PlanError(f"{s} is not on the belt")


def ring_path(g: dict, a: float, b: float) -> list[tuple[float, float]]:
    """The floor points a tote passes riding the loop on from ``a`` to ``b``: every corner on
    the way, and the point at ``b``. From a point to itself is once round."""
    r = ring(g)
    length = r["length"]
    span = (b - a) % length or length
    turns = sorted(((c - a) % length, p) for c, p in r["corners"] if 0 < (c - a) % length < span)
    return [p for _, p in turns] + [_belt_point(r["corners"], b % length, length)]


def trunk_path(g: dict, a: float, b: float) -> list[tuple[float, float]]:
    """The floor points a tote passes riding decant's trunk on from ``a`` to ``b``."""
    t = trunk(g)
    if not 0 <= a <= b <= t["length"]:
        raise PlanError(f"decant's trunk does not run from {a} to {b}")
    return [p for c, p in t["corners"] if a < c < b] + [_belt_point(t["corners"], b, None)]


# -- the lines totes stand on, each given head first --------------------------------------------


def out_spur(g: dict, aisle: int) -> list[tuple[float, float]]:
    """Where totes stand between an out-lift's foot and the loop, the one next to join first."""
    x, z = lift_x(g, aisle, "out"), g["z"]["north"]
    return [(x, round(z + QUEUE_PITCH * (i + 1), 3)) for i in range(OUT_SPUR_PLACES)]


def in_spur(g: dict, aisle: int) -> list[tuple[float, float]]:
    """Where totes stand between the loop and an in-lift, the one the lift takes next first.
    The lift's own platform is not one of them: a tote waits in front of it, never on it."""
    x, z = lift_x(g, aisle, "in"), g["z"]["lift"]
    return [(x, round(z - QUEUE_PITCH * (i + 1), 3)) for i in range(SPUR_PLACES)]


def station_out(g: dict, station: int) -> dict:
    """A station's out leg: where totes stand on it, the one next to join the loop first, and
    the corner a tote turns leaving the port."""
    p = station_points(g, station)
    x, z = p["out"]
    return {
        "places": [(x, round(z + QUEUE_PITCH * (OUT_LEG_PLACES - i), 3)) for i in range(OUT_LEG_PLACES)],
        "approach": [p["out"]],
    }


def decant_return(g: dict) -> list[tuple[float, float]]:
    """Where decant's totes stand coming back to the loop's south-east corner, the one next to
    join first."""
    x, z = g["loop_x"][1], g["z"]["south"]
    return [(round(x + QUEUE_PITCH * (i + 1), 3), z) for i in range(RETURN_PLACES)]


def route(g: dict, start: str, end: str) -> list[tuple[float, float]]:
    """The way a tote rides from one named point to another, as floor points."""
    key = (*_signature(g), start, end)
    if key not in _ROUTES:
        nodes, edges = network(g)

        def span(a: str, b: str) -> float:
            return abs(nodes[a][0] - nodes[b][0]) + abs(nodes[a][1] - nodes[b][1])

        best = {start: 0.0}
        came: dict[str, str] = {}
        heap = [(0.0, start)]
        while heap:
            cost, at = heapq.heappop(heap)
            if at == end:
                break
            if cost > best.get(at, math.inf):
                continue
            for nxt in edges.get(at, ()):
                c = cost + span(at, nxt)
                if c < best.get(nxt, math.inf):
                    best[nxt], came[nxt] = c, at
                    heapq.heappush(heap, (c, nxt))
        if end not in best:
            raise PlanError(f"no conveyor runs from {start} to {end}")
        names = [end]
        while names[-1] != start:
            names.append(came[names[-1]])
        _ROUTES[key] = straighten([nodes[n] for n in reversed(names)])
    return _ROUTES[key]


def straighten(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """``points`` without the ones a straight run passes through."""
    out = [points[0]]
    for i in range(1, len(points) - 1):
        a, b, c = out[-1], points[i], points[i + 1]
        if (a[0] == b[0] == c[0]) or (a[1] == b[1] == c[1]):
            continue
        if b != out[-1]:
            out.append(b)
    if points[-1] != out[-1] or len(out) == 1:
        out.append(points[-1])
    return out


def run_length(points: list[tuple[float, float]]) -> float:
    return sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(points, points[1:]))


def conveyor_runs(g: dict) -> list[list[tuple[float, float]]]:
    """Every conveyor as a centreline, for the renderer and the floor plan: the loop, each
    lift's spur, each station's legs, and decant's trunks and sidings."""
    nodes, _ = network(g)
    runs = [[nodes[n] for n in ("NW", "NE", "SE", "SW", "NW")]]
    for k in range(g["aisles"]):
        runs.append([nodes[f"O{k}"], nodes[f"MO{k}"]])
        runs.append([nodes[f"DI{k}"], nodes[f"I{k}"]])
    for j in range(len(g["station_xs"])):
        runs.append([nodes[n] for n in (f"DS{j}", f"Q{j}", f"P{j}", f"X{j}", f"MS{j}")])
    if g["decant_zs"]:
        runs.append([nodes[n] for n in ("NE", "BN", "TN", "TS", "BS", "SE")])
        for j in range(len(g["decant_zs"])):
            runs.append([nodes[n] for n in (f"DD{j}", f"E{j}", f"F{j}", f"MD{j}")])
    return runs


def footprints(g: dict) -> list[tuple[str, float, float, float, float]]:
    """The module's fixed furniture as floor boxes ``(name, x0, x1, z0, z1)``, none
    overlapping another: the structure with its lifts, the loop, each station's counter and
    tote legs, and decant's conveyors."""
    half = CONV_W / 2
    sx0, sx1, _, rz1 = g["structure"]
    z, (wx, ex) = g["z"], g["loop_x"]
    loop_top = z["north"] + half
    boxes = [
        ("asrs-structure", sx0, sx1, loop_top, rz1),
        ("asrs-loop", wx - half, ex + half, z["south"] - half, loop_top),
    ]
    for j, x in enumerate(g["station_xs"]):
        boxes.append((f"asrs-station-{j + 1}", x + CARTON_DX[0] - 0.25, x + CARTON_DX[-1] + 0.25,
                      z["counter"] - 0.3, z["counter"] + 0.3))
        boxes.append((f"asrs-station-legs-{j + 1}", x - LEG_DX - half, x + LEG_DX + half,
                      z["counter"] + 0.3, z["south"] - half))
    if g["decant_zs"]:
        d = g["decant_x"]
        boxes.append(("asrs-decant-conveyor", ex + half, d["siding"] + half, z["south"] - half, g["decant_top"] + half))
    return [(name, round(a, 3), round(b, 3), round(c, 3), round(e, 3)) for name, a, b, c, e in boxes]
