"""Navigation graph, shortest paths, and pluggable task-sequencing strategies.

Two separable concerns live here:

**Travel rendering** — how an actor physically moves. Corridors are declared once as
axis-aligned segments; their intersections become graph nodes and each location attaches
by a short spur. A move between two stops is the shortest path on that graph. The
generator bakes the resulting polyline into the motion event, so the frontend interpolates
a route it never has to compute — travel *time* (length ÷ speed) and the *rendered route*
are guaranteed to be the same thing.

**Sequencing** — the order stops are visited. A pluggable strategy per task type. The MVP
ships ``as_released`` and ``serpentine`` (the S-shape heuristic most WMS actually run);
an optimal single-block router (Ratliff-Rosenthal) is a post-MVP swap that changes only
which strategy is registered, because travel is measured from the same graph either way.
"""

from __future__ import annotations

import heapq
import math

import config
from dataclasses import dataclass
from typing import Callable, Literal, Protocol, Sequence

Point = tuple[float, float]  # (x, z)

#: Coordinate quantisation for node identity. Corridors are declared on whole/half metres,
#: so 3 decimals is far finer than any real intersection while killing float dupes.
_Q = 3


def _key(p: Point) -> Point:
    return (round(p[0], _Q), round(p[1], _Q))


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


@dataclass(frozen=True)
class Segment:
    """A traversable corridor.

    ``axis='x'`` runs east-west at a fixed z; ``axis='z'`` runs north-south at a fixed x.
    """

    axis: Literal["x", "z"]
    fixed: float
    lo: float
    hi: float

    def __post_init__(self) -> None:
        if self.hi <= self.lo:
            raise ValueError(f"segment hi must exceed lo: {self}")

    def point_at(self, t: float) -> Point:
        return (t, self.fixed) if self.axis == "x" else (self.fixed, t)

    def coord_of(self, p: Point) -> float:
        return p[0] if self.axis == "x" else p[1]

    def contains(self, t: float, eps: float = 1e-6) -> bool:
        return self.lo - eps <= t <= self.hi + eps

    def closest(self, p: Point) -> tuple[Point, float]:
        """Nearest point on this segment to ``p``, and the distance to it."""
        t = min(max(self.coord_of(p), self.lo), self.hi)
        q = self.point_at(t)
        return q, _dist(p, q)


class NavGraph:
    """Undirected metric graph built from axis-aligned corridors."""

    def __init__(self) -> None:
        self._segments: list[Segment] = []
        self._seg_nodes: list[set[float]] = []
        self._adj: dict[Point, list[tuple[Point, float]]] = {}
        self._attached: dict[str, Point] = {}
        self._finalized = False

    # -- construction ------------------------------------------------------------------

    def segments(self) -> tuple["Segment", ...]:
        """The corridors, for callers that reason about the network geometrically."""
        return tuple(self._segments)

    def segments_json(self) -> list[dict]:
        """The corridor network as data, for the bundle.

        Dimensions alone do not describe a building: two warehouses with identical
        racking can have completely different travel topology. Carrying the segments
        makes a layout self-describing — an adapter states a customer's aisles rather
        than hoping ours resemble theirs, and motion synthesis has a graph to route on.
        """
        return [
            {"axis": seg.axis, "fixed": seg.fixed, "lo": seg.lo, "hi": seg.hi}
            for seg in self._segments
        ]

    def add_segment(self, seg: Segment) -> None:
        if self._finalized:
            raise RuntimeError("cannot add segments after finalize()")
        self._segments.append(seg)
        self._seg_nodes.append({seg.lo, seg.hi})

    def _link(self, a: Point, b: Point) -> None:
        if a == b:
            return
        w = _dist(a, b)
        self._adj.setdefault(a, []).append((b, w))
        self._adj.setdefault(b, []).append((a, w))

    def finalize(self) -> None:
        """Cut every crossing into both segments, then chain each segment's nodes."""
        for i, seg_a in enumerate(self._segments):
            if seg_a.axis != "x":
                continue
            for j, seg_b in enumerate(self._segments):
                if seg_b.axis != "z":
                    continue
                # seg_a is z = fixed_a over x in [lo_a, hi_a]; seg_b is x = fixed_b over z.
                if seg_a.contains(seg_b.fixed) and seg_b.contains(seg_a.fixed):
                    self._seg_nodes[i].add(seg_b.fixed)
                    self._seg_nodes[j].add(seg_a.fixed)

        for seg, coords in zip(self._segments, self._seg_nodes):
            ordered = sorted(coords)
            for a, b in zip(ordered, ordered[1:]):
                self._link(_key(seg.point_at(a)), _key(seg.point_at(b)))

        self._finalized = True

    def attach(self, loc_id: str, p: Point) -> None:
        """Bind a location to the network via the shortest spur to any corridor."""
        if not self._finalized:
            raise RuntimeError("finalize() before attaching locations")

        best: tuple[float, int, Point] | None = None
        for idx, seg in enumerate(self._segments):
            q, d = seg.closest(p)
            if best is None or d < best[0]:
                best = (d, idx, q)
        if best is None:
            raise RuntimeError("navigation graph has no segments")

        _, idx, q = best
        seg = self._segments[idx]
        anchor = _key(q)

        # Splice the anchor into its segment so the spur meets a real node.
        if anchor not in self._adj:
            t = seg.coord_of(q)
            existing = sorted(self._seg_nodes[idx])
            lower = max((c for c in existing if c <= t), default=None)
            upper = min((c for c in existing if c >= t), default=None)
            if lower is not None and upper is not None and lower != upper:
                a, b = _key(seg.point_at(lower)), _key(seg.point_at(upper))
                self._adj[a] = [(n, w) for n, w in self._adj.get(a, []) if n != b]
                self._adj[b] = [(n, w) for n, w in self._adj.get(b, []) if n != a]
                self._link(a, anchor)
                self._link(anchor, b)
            elif lower is not None:
                self._link(_key(seg.point_at(lower)), anchor)
            elif upper is not None:
                self._link(anchor, _key(seg.point_at(upper)))
            self._seg_nodes[idx].add(t)

        node = _key(p)
        if node != anchor:
            self._link(node, anchor)
        self._attached[loc_id] = node

    # -- queries -----------------------------------------------------------------------

    @property
    def adjacency(self) -> dict[Point, list[tuple[Point, float]]]:
        """The whole graph, yard included. Read-only by convention."""
        return self._adj

    #: Whether a floor point is inside the building. The facility sets it from its outline;
    #: a bare graph (tests, imported layouts) treats everything north of the dock face as in.
    indoors: Callable[[Point], bool] = staticmethod(lambda p: p[1] >= 0)

    @property
    def floor_adjacency(self) -> dict[Point, list[tuple[Point, float]]]:
        """The graph indoors, as the traffic planner walks it for powered units.

        The yard is joined to the floor at the door points in the wall. Walking the whole
        graph, a detour around a blocked dock corridor went out through one door, along the
        yard's approach road and in through the next: loaders drove through the wall to the
        front of the trailer on the door they were loading.
        """
        inside = self.indoors
        return {
            a: [(b, w) for b, w in nbrs if inside(b)]
            for a, nbrs in self._adj.items()
            if inside(a)
        }

    def node_of(self, loc_id: str) -> Point:
        try:
            return self._attached[loc_id]
        except KeyError:
            raise KeyError(f"location not attached to navigation graph: {loc_id}") from None

    def shortest_path(self, from_loc: str, to_loc: str) -> tuple[list[Point], float]:
        """Dijkstra between two attached locations. Returns (polyline, metres); cached, as the
        graph never changes once built and the traffic planner asks for the same pairs often."""
        cache = self.__dict__.setdefault("_sp_cache", {})
        key = (from_loc, to_loc)
        if key not in cache:
            points, metres = self._shortest_path(from_loc, to_loc)
            cache[key] = (tuple(points), metres)
        points, metres = cache[key]
        return list(points), metres

    def _shortest_path(self, from_loc: str, to_loc: str) -> tuple[list[Point], float]:
        start = self.node_of(from_loc)
        goal = self.node_of(to_loc)
        if start == goal:
            return [start], 0.0

        dist: dict[Point, float] = {start: 0.0}
        prev: dict[Point, Point] = {}
        seen: set[Point] = set()
        pq: list[tuple[float, Point]] = [(0.0, start)]

        while pq:
            d, node = heapq.heappop(pq)
            if node in seen:
                continue
            seen.add(node)
            if node == goal:
                break
            for nxt, w in self._adj.get(node, ()):
                if nxt in seen:
                    continue
                nd = d + w
                if nd < dist.get(nxt, math.inf) - 1e-12:
                    dist[nxt] = nd
                    prev[nxt] = node
                    heapq.heappush(pq, (nd, nxt))

        if goal not in dist:
            raise RuntimeError(f"no route between {from_loc} and {to_loc}")

        path = [goal]
        while path[-1] != start:
            path.append(prev[path[-1]])
        path.reverse()
        return simplify(path), dist[goal]

    def route_length(self, from_loc: str, to_loc: str) -> float:
        return self.shortest_path(from_loc, to_loc)[1]


def simplify(points: Sequence[Point], eps: float = 1e-6) -> list[Point]:
    """Drop collinear interior waypoints — fewer points in every baked path."""
    if len(points) <= 2:
        return list(points)
    out = [points[0]]
    for prev, cur, nxt in zip(points, points[1:], points[2:]):
        cross = (cur[0] - prev[0]) * (nxt[1] - prev[1]) - (cur[1] - prev[1]) * (nxt[0] - prev[0])
        if abs(cross) > eps:
            out.append(cur)
    out.append(points[-1])
    return out


#: Lateral offset from the centre of a lane, in metres. Traffic keeps right, so opposing
#: flows run on opposite sides and do not drive through each other. Sized to fit inside the
#: 2.5 m of clear aisle between the two lines of standing operators.
def LANE_OFFSET() -> float:
    """Wide enough that two machines meeting in an aisle clear with real daylight."""
    return config.active().policy.physics.lane_offset_m


def _right_normal(a: Point, b: Point) -> Point:
    """Unit normal to the right of travel from ``a`` to ``b``."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dz)
    if length < 1e-9:
        return (0.0, 0.0)
    return (dz / length, -dx / length)


def keep_right(
    points: Sequence[Point], offset: float | None = None, square_ends: bool | tuple[bool, bool] = False
) -> list[Point]:
    """Shift a route onto the right-hand side of its lane.

    Everything travelling the same corridor on the same centreline drives through everything
    else coming the other way. Offsetting to the right of travel gives every aisle and the
    yard lane two lanes, so opposing traffic passes instead of interpenetrating.

    The endpoints are left alone: they are the actual pick face, door or slot the move
    starts and ends at, and the app checks that a baked path begins and ends there.
    Interior points take the average of their two adjacent segment normals, which keeps the
    polyline connected and rounds the corners slightly — the vehicle swings wide, which is
    what it would do anyway.

    ``square_ends`` shifts the point next to each end straight across its corridor, onto the
    lane, rather than along the corner's bisector. A route's first and
    last legs are the spurs onto the locations it joins, and the bisector slid the corner
    along the corridor too, so a machine reached a pick face at 20-40 degrees off square and
    left it at another angle: most of the turning findings at the start of a move, and two
    pickers skewed across the aisle into each other. Square, it arrives nose-in, facing the
    way the planner's ground for a goal assumes, and backs straight out. A pair squares the
    start and the end separately; a point next to both ends is squared to whichever asks.
    """
    square_start, square_end = (square_ends, square_ends) if isinstance(square_ends, bool) else square_ends
    if offset is None:
        offset = LANE_OFFSET()
    if offset == 0 or len(points) < 2:
        return list(points)

    # A straight two-point run has no interior point to shift, so opposing traffic on it
    # would still share one line. Give it a midpoint to push aside — this is what separates
    # the yard lane, where trucks run slot to slot in a straight line.
    if len(points) == 2:
        mid = ((points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2)
        points = [points[0], mid, points[1]]

    out: list[Point] = [points[0]]
    last = len(points) - 2
    for i in range(1, len(points) - 1):
        before = _right_normal(points[i - 1], points[i])
        after = _right_normal(points[i], points[i + 1])
        first_sq = square_start and i == 1
        last_sq = square_end and i == last
        if first_sq and not last_sq:
            before = after
        elif last_sq and not first_sq:
            after = before
        nx, nz = before[0] + after[0], before[1] + after[1]
        length = math.hypot(nx, nz)
        if length < 1e-9:
            out.append(points[i])
            continue
        out.append((points[i][0] + nx / length * offset, points[i][1] + nz / length * offset))
    out.append(points[-1])
    return out


#: Pulling alongside a pick face (`park_alongside`): the lane change starts this far before the
#: face, and the last this-much is straight along it, so the machine stops square to the aisle.
#: Leaving back the way it came, the straight is a machine backing off the face along the
#: aisle before it swings into its lane — at 0.6 m it swung round within a metre of the face.
PARK_LEAD_M = 4.0
PARK_TAIL_M = 1.5
#: Longest end leg that is a spur onto a face rather than a corridor of its own.
PARK_SPUR_M = 2.5


def park_alongside(
    points: Sequence[Point], start: bool, end: bool, lead: float = PARK_LEAD_M, tail: float = PARK_TAIL_M,
) -> list[Point]:
    """Leave or reach a pick face along the aisle, rather than nose-in off a spur.

    An order picker or a pallet jack picks from the side: it stops alongside the rack, parallel
    to the aisle, and drives on along it. Drawn nose-in, it turned 90 degrees
    inside the 0.4 m spur from its lane — the turning check's largest class — and lay across
    half the aisle, into whoever stood at the face opposite. Here the lane change runs over
    the last few metres of the aisle instead, ending straight along it at the face. Works on a
    lane polyline (after `keep_right`), where the point next to the end is the corner onto
    the spur; ends that are not a short side spur are left alone. ``lead`` and ``tail`` are the
    lane change and the straight; a cart pushed by hand needs far less of both than a machine.
    """
    out = list(points)
    if end and len(out) >= 3:
        f, c, b = out[-1], out[-2], out[-3]
        edit = _alongside(f, c, b, lead, tail)
        if edit is not None:
            out[-2:] = [*reversed(edit), f]
    if start and len(out) >= 3:
        f, c, d = out[0], out[1], out[2]
        edit = _alongside(f, c, d, lead, tail)
        if edit is not None:
            out[:2] = [f, *edit]
    return out


def _alongside(
    face: Point, corner: Point, along: Point, lead: float = PARK_LEAD_M, tail: float = PARK_TAIL_M,
) -> tuple[Point, Point] | None:
    """(beside the face, lane point) for a face spurred off `corner` on the leg to `along`."""
    leg, spur = _dist(corner, along), _dist(corner, face)
    if leg < 1e-6 or spur < 1e-6 or spur > PARK_SPUR_M:
        return None
    u = ((along[0] - corner[0]) / leg, (along[1] - corner[1]) / leg)
    if abs(u[0] * (face[0] - corner[0]) + u[1] * (face[1] - corner[1])) > 0.3 * spur:
        return None
    d = min(lead, leg / 2)
    t = min(tail, d / 2)
    return (face[0] + u[0] * t, face[1] + u[1] * t), (corner[0] + u[0] * d, corner[1] + u[1] * d)


def polyline_3d(points: Sequence[Point], y: float = 0.0) -> list[list[float]]:
    """Project a 2D route into the app's Vec3 path payload."""
    return [[round(x, 2), round(y, 2), round(z, 2)] for x, z in points]


def round_corners(points: Sequence[Point], radius: float = 4.0) -> list[Point]:
    """Replace each interior corner with a short arc.

    A graph route turns through right angles, which a vehicle cannot do. Cutting each
    corner with a quadratic arc gives the turn a radius, so a truck leaving a dock sweeps
    onto the yard lane instead of pivoting on the spot.
    """
    if len(points) < 3:
        return list(points)

    out: list[Point] = [points[0]]
    for i in range(1, len(points) - 1):
        prev, here, nxt = points[i - 1], points[i], points[i + 1]
        in_len = _dist(prev, here)
        out_len = _dist(here, nxt)
        r = min(radius, in_len / 2, out_len / 2)
        if r < 0.2:
            out.append(here)
            continue

        start = (
            here[0] + (prev[0] - here[0]) / in_len * r,
            here[1] + (prev[1] - here[1]) / in_len * r,
        )
        end = (
            here[0] + (nxt[0] - here[0]) / out_len * r,
            here[1] + (nxt[1] - here[1]) / out_len * r,
        )
        out.append(start)
        # Sample the arc in proportion to its size. A fixed four points made a wide corner
        # a visible polygon: a rig taking a 90-degree turn on a 13 m radius stepped through
        # it in 50-degree jumps, which reads as the vehicle snapping round rather than
        # sweeping. Small corners still get a handful of points and cost nothing.
        steps = max(4, min(16, int(r * 2)))
        for k in range(1, steps):
            t = k / steps
            u = 1 - t
            out.append(
                (
                    u * u * start[0] + 2 * u * t * here[0] + t * t * end[0],
                    u * u * start[1] + 2 * u * t * here[1] + t * t * end[1],
                )
            )
        out.append(end)
    out.append(points[-1])
    return out


def bezier(p0: Point, p1: Point, p2: Point, p3: Point, samples: int = 12) -> list[Point]:
    """Sample a cubic Bezier. Used for dock manoeuvres, which are curves, not right angles."""
    out: list[Point] = []
    for i in range(samples + 1):
        t = i / samples
        u = 1 - t
        x = u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0]
        z = u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1]
        out.append((x, z))
    return out


def travel_ms(points: Sequence[Point], speed_mps: float) -> int:
    """Time to drive a polyline at one speed: arc length over speed.

    There was a corner model here — a per-vertex speed factor that charged extra time for
    a sharp turn, mirrored vertex-for-vertex in the app's motion.ts so the drawn brake and
    the event duration were one fact. It went, and the reason is worth keeping.

    A duration derived from a speed model is a duration this generator invented. When the
    same replay has to run on a customer's task log, there is no speed model to invent it
    from: the record gives a start, an end, and a place, and the animation must be a
    projection of exactly that. Anything else is a number the twin made up sitting in a
    field the customer will read as theirs. So travel time is arc over class speed here,
    and the app draws it uniformly — one rule, and it survives the change of source.
    """
    if len(points) < 2:
        return 1
    metres = sum(_dist(points[i - 1], points[i]) for i in range(1, len(points)))
    return max(int(metres / max(speed_mps, 0.1) * 1000), 1)


# --------------------------------------------------------------------------------------
# Sequencing strategies
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stop:
    """One visit in a task run. ``aisle``/``z`` let a strategy sequence without id parsing."""

    loc_id: str
    aisle: int | None
    z: float
    payload: object = None


TaskType = Literal["PICK", "PUTAWAY", "REPLEN"]


class RoutingStrategy(Protocol):
    id: str
    task_type: TaskType

    def route(self, stops: Sequence[Stop], graph: NavGraph) -> list[Stop]: ...


@dataclass(frozen=True)
class AsReleased:
    """Visit stops in pick-list order — the naive baseline."""

    task_type: TaskType = "PICK"
    id: str = "asReleased"

    def route(self, stops: Sequence[Stop], graph: NavGraph) -> list[Stop]:
        return list(stops)


@dataclass(frozen=True)
class Serpentine:
    """S-shape traversal: aisles in order, alternating direction within each.

    The heuristic most WMS actually run, and the MVP default. Travel falls out of the
    graph, so swapping this for an optimal router genuinely shortens the walk rather than
    relabelling it.
    """

    task_type: TaskType = "PICK"
    id: str = "serpentine"

    def route(self, stops: Sequence[Stop], graph: NavGraph) -> list[Stop]:
        by_aisle: dict[int, list[Stop]] = {}
        loose: list[Stop] = []
        for stop in stops:
            if stop.aisle is None:
                loose.append(stop)
            else:
                by_aisle.setdefault(stop.aisle, []).append(stop)

        ordered: list[Stop] = []
        for i, aisle in enumerate(sorted(by_aisle)):
            run = sorted(by_aisle[aisle], key=lambda s: s.z, reverse=bool(i % 2))
            ordered.extend(run)
        ordered.extend(loose)
        return ordered


@dataclass(frozen=True)
class NearestOpen:
    """Greedy nearest-next sequencing, used for putaway and replen runs."""

    task_type: TaskType = "PUTAWAY"
    id: str = "nearestOpen"

    def route(self, stops: Sequence[Stop], graph: NavGraph) -> list[Stop]:
        remaining = list(stops)
        if not remaining:
            return []
        ordered = [remaining.pop(0)]
        while remaining:
            here = ordered[-1].loc_id
            nxt = min(remaining, key=lambda s: graph.route_length(here, s.loc_id))
            remaining.remove(nxt)
            ordered.append(nxt)
        return ordered


STRATEGIES: dict[str, Callable[[], RoutingStrategy]] = {
    "asReleased": AsReleased,
    "serpentine": Serpentine,
    "nearestOpen": NearestOpen,
}


def strategy(name: str) -> RoutingStrategy:
    try:
        return STRATEGIES[name]()
    except KeyError:
        known = ", ".join(sorted(STRATEGIES))
        raise SystemExit(f"unknown routing strategy '{name}' (known: {known})") from None
