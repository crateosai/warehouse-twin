"""Traffic without collisions: Safe Interval Path Planning over the travel graph.

Every self-propelled move is planned in space *and* time against the moves already planned,
and then reserved, so the next one plans around it. That is prioritized planning — first
planned, first served — with SIPP as the single-agent planner: M. Phillips and
M. Likhachev, "SIPP: Safe Interval Path Planning for Dynamic Environments," ICRA 2011. The
structure follows `whoenig/libMultiRobotPlanning` (MIT), `sipp.hpp`. No maintained Python
package does SIPP on a general graph in continuous time, which is the only reason this is
written out rather than imported; it is kept to the algorithm and nothing else.

**What is reserved.** The ground, as a grid of cells. A vehicle is a rectangle — its length
along its heading, its width across — and as it drives its drawn path, every cell whose centre
the rectangle covers is marked busy for the time it covers it. Rectangles rather than discs
because of the keep-right lanes: opposing traffic in a 4.1 m aisle runs 1.7 m apart, and a
1.15 m machine clears one coming the other way by 0.55 m. A disc big enough to hold the
machine's length would say they collide, and no two machines would ever pass in an aisle.

**What is planned.** A route over graph nodes, with waits only at nodes. A node's safe
intervals are when no one else covers the ground a stopped vehicle would stand on there; an
edge is taken at the earliest departure at which the cells it sweeps — on its own lane, offset
to the right, and round the corner the drawn path turns there — are all
clear. A move ends only where the vehicle can stay: its goal must be clear for good, since it
stands there until it next moves. A* over (node, safe interval), heuristic the straight-line
time.

**What the plan becomes.** `SimContext.move` draws the route the way it always has (keep right,
round the corners), places each wait on that drawn path at its node, times every vertex, and
reserves *that* — the path and timeline the app will draw and the fidelity harness will check —
rather than the graph approximation it planned on.

**When there is no plan.** A search that exceeds its budget, or a goal that is held for good,
returns ``None``, and the caller moves the vehicle unplanned exactly as before this module
existed. Every such move is counted in `ReservationTable.unplanned`, so the report says how
many were not planned rather than the collision count quietly absorbing them.
"""

from __future__ import annotations

import bisect
import heapq
import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

Point = tuple[float, float]
Cell = tuple[int, int]

#: Cell edge, metres. Half a metre resolves the 0.55 m daylight between opposing lanes.
CELL_M = 0.5
#: Slack either side of every reservation, so an approximate plan cannot graze a precise one.
MARGIN_MS = 600
#: Spans longer than this are holds (a vehicle standing), kept apart from passing traffic
#: so a lookup can binary-search the passes and only has to scan the few holds.
SHORT_MS = 90_000
#: How much later than free flow the shortest route may arrive, waits and all, before the
#: whole graph is searched for a way round. Most moves need a few seconds' wait on their
#: own route; searching the building for each of them was nine-tenths of the cost.
DETOUR_AFTER_MS = 30_000
#: A search that expands more states than this gives up and moves unplanned.
MAX_EXPANSIONS = 800
FOREVER = 2**62
#: How long a vehicle must be able to stand where it stops. Every move ends in a hold that
#: lasts until the vehicle next moves, which nobody knows yet, so the goal must be clear for
#: good: arriving in a gap before someone planned earlier drives through the spot put a
#: loader in a staging lane seconds before the jack bringing the pallet arrived in it
#:. A plan waits for everyone already planned past its goal instead.
STAYS_MS = FOREVER // 2
#: How much of each straight leg the corner sweep includes either side of its arc.
CORNER_LEG_M = 0.3


@dataclass(frozen=True)
class Footprint:
    """A vehicle's rectangle, metres: `length` along its heading, `width` across, centred."""

    length: float
    width: float


@dataclass
class TimedRoute:
    """Graph nodes with the time the vehicle reaches each and the time it leaves it."""

    nodes: list[Point]
    arrive: list[int]
    depart: list[int]

    @property
    def end_ms(self) -> int:
        return self.arrive[-1]


def _heading(a: Point, b: Point) -> float:
    return math.atan2(b[0] - a[0], b[1] - a[1])


def rect_cells(centre: Point, heading: float, fp: Footprint) -> list[Cell]:
    """Cells whose centres the rectangle covers."""
    fx, fz = math.sin(heading), math.cos(heading)
    hl, hw = fp.length / 2, fp.width / 2
    reach = math.hypot(hl, hw)
    x0 = math.floor((centre[0] - reach) / CELL_M)
    x1 = math.floor((centre[0] + reach) / CELL_M)
    z0 = math.floor((centre[1] - reach) / CELL_M)
    z1 = math.floor((centre[1] + reach) / CELL_M)
    out: list[Cell] = []
    for ix in range(x0, x1 + 1):
        dx = (ix + 0.5) * CELL_M - centre[0]
        for iz in range(z0, z1 + 1):
            dz = (iz + 0.5) * CELL_M - centre[1]
            if abs(dx * fx + dz * fz) <= hl and abs(dx * fz - dz * fx) <= hw:
                out.append((ix, iz))
    return out


def sweep(points: Sequence[Point], times: Sequence[float], fp: Footprint) -> dict[Cell, tuple[float, float]]:
    """Every cell a rectangle covers driving `points` at `times`, with when it first and last does.

    Sampled every half cell along each segment, holding the heading of the segment it is on;
    a zero-length segment is a wait, and holds the heading it arrived with. Vectorised: this
    runs for every move reserved, and one rectangle test per sample in Python was the single
    largest cost of planning a day.
    """
    xs: list = []
    zs: list = []
    ts: list = []
    hs: list = []
    heading = _heading(points[0], points[1]) if len(points) > 1 else 0.0
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length > 1e-6:
            heading = _heading(a, b)
        steps = max(1, math.ceil(length / (CELL_M / 2)))
        u = np.arange(steps + 1) / steps
        xs.append(a[0] + (b[0] - a[0]) * u)
        zs.append(a[1] + (b[1] - a[1]) * u)
        ts.append(times[i] + (times[i + 1] - times[i]) * u)
        hs.append(np.full(steps + 1, heading))
    if len(points) == 1:
        xs, zs, ts, hs = [np.array([points[0][0]])], [np.array([points[0][1]])], [np.array([times[0]], dtype=float)], [np.array([heading])]
    x, z, t, h = (np.concatenate(v) for v in (xs, zs, ts, hs))
    hl, hw = fp.length / 2, fp.width / 2
    r = math.ceil(math.hypot(hl, hw) / CELL_M) + 1
    off = np.arange(-r, r + 1)
    ox, oz = np.meshgrid(off, off, indexing="ij")
    ox, oz = ox.ravel(), oz.ravel()
    ix = np.floor(x / CELL_M).astype(np.int64)[:, None] + ox[None, :]
    iz = np.floor(z / CELL_M).astype(np.int64)[:, None] + oz[None, :]
    dx = (ix + 0.5) * CELL_M - x[:, None]
    dz = (iz + 0.5) * CELL_M - z[:, None]
    fx, fz = np.sin(h)[:, None], np.cos(h)[:, None]
    inside = (np.abs(dx * fx + dz * fz) <= hl) & (np.abs(dx * fz - dz * fx) <= hw)
    ci, cz = ix[inside], iz[inside]
    ct = np.broadcast_to(t[:, None], inside.shape)[inside]
    covered: dict[Cell, tuple[float, float]] = {}
    if ci.size == 0:
        return covered
    key = (ci << 32) + (cz & 0xFFFFFFFF)
    order = np.lexsort((ct, key))
    key, ci, cz, ct = key[order], ci[order], cz[order], ct[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], key.size] - 1
    for s_, e_ in zip(starts.tolist(), ends.tolist()):
        covered[(int(ci[s_]), int(cz[s_]))] = (float(ct[s_]), float(ct[e_]))
    return covered


@dataclass
class ReservationTable:
    """Who covers each cell of ground, and when. Sorted by start within a cell."""

    cells: dict[Cell, list[tuple[int, int, str]]] = field(default_factory=dict)
    #: Spans longer than SHORT_MS, per cell, unsorted: vehicles standing somewhere.
    long: dict[Cell, list[tuple[int, int, str]]] = field(default_factory=dict)
    #: The latest end of any short span on each cell (standing holds are in `long`). A cell
    #: with nothing ending after a lookup's start and no one standing on it is skipped, and
    #: planning in time order makes that most of them.
    until: dict[Cell, int] = field(default_factory=dict)
    #: Moves that could not be planned and went unplanned, by reason.
    unplanned: dict[str, int] = field(default_factory=dict)
    #: States the planner expanded, across every plan: the cost, for the report.
    expansions: int = 0
    #: Plans that began with someone planned earlier crossing the ground the vehicle stood
    #: on: an overlap the planner inherits rather than causes.
    overlapped_starts: int = 0

    def occupy(self, cell: Cell, start: int, end: int, owner: str) -> None:
        span = (start - MARGIN_MS, end + MARGIN_MS, owner)
        if span[1] - span[0] > SHORT_MS:
            self.long.setdefault(cell, []).append(span)
        else:
            self._short(cell, span)

    def _short(self, cell: Cell, span: tuple[int, int, str]) -> None:
        bisect.insort(self.cells.setdefault(cell, []), span)
        if span[1] > self.until.get(cell, -1):
            self.until[cell] = span[1]

    def reserve(self, owner: str, points: Sequence[Point], times: Sequence[int], fp: Footprint) -> None:
        """Mark the ground a drawn, timed path covers."""
        for cell, (lo, hi) in sweep(points, times, fp).items():
            self.occupy(cell, int(lo), int(hi), owner)

    def hold(self, owner: str, at: Point, heading: float, fp: Footprint, start: int, end: int = FOREVER) -> None:
        """A vehicle standing still: at a stop doing its task, or parked until it next moves."""
        for cell in rect_cells(at, heading, fp):
            self.occupy(cell, start, end, owner)

    def release(self, owner: str, at: Point, heading: float, fp: Footprint, start: int, until: int) -> None:
        """Cut an open-ended hold short: the vehicle left at `until`. Only ever frees ground."""
        for cell in rect_cells(at, heading, fp):
            spans = self.long.get(cell, [])
            for i, (s, e, who) in enumerate(spans):
                if who == owner and s == start - MARGIN_MS and e > until + MARGIN_MS:
                    span = (s, until + MARGIN_MS, who)
                    if span[1] - span[0] > SHORT_MS:
                        spans[i] = span
                    else:
                        # Short once cut: it joins the sorted passes, so the long list only
                        # ever holds vehicles standing now or stays that really were long.
                        # Left here, every stop of the day piled up on its cells and each
                        # lookup scanned them all — most of a five-minute generation.
                        del spans[i]
                        if not spans:
                            del self.long[cell]
                        self._short(cell, span)
                    break

    def busy(self, cell: Cell, lo: int, hi: int, owner: str) -> Iterable[tuple[int, int]]:
        """Other owners' spans on this cell that overlap [lo, hi]."""
        if self.until.get(cell, -1) < lo and cell not in self.long:
            return
        spans = self.cells.get(cell)
        if spans:
            # A short span overlapping `lo` started no earlier than SHORT_MS before it.
            for i in range(bisect.bisect_left(spans, (lo - SHORT_MS - 2 * MARGIN_MS,)), len(spans)):
                s, e, who = spans[i]
                if s > hi:
                    break
                if e >= lo and who != owner:
                    yield s, e
        for s, e, who in self.long.get(cell, ()):
            if s <= hi and e >= lo and who != owner:
                yield s, e


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    spans.sort()
    out: list[tuple[int, int]] = []
    for s, e in spans:
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def _right_of(a: Point, b: Point, offset: float) -> tuple[Point, Point]:
    dx, dz = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dz) or 1.0
    nx, nz = dz / length * offset, -dx / length * offset
    return (a[0] + nx, a[1] + nz), (b[0] + nx, b[1] + nz)


class Planner:
    """SIPP for one vehicle class over a graph's adjacency, against a reservation table."""

    def __init__(self, adjacency: dict[Point, list[tuple[Point, float]]], table: ReservationTable, fp: Footprint, lane_offset: float) -> None:
        self._adj = adjacency
        self._table = table
        self._fp = fp
        self._lane = lane_offset
        self._edge_cache: dict[tuple[Point, Point], list[tuple[Cell, float, float]]] = {}
        self._ground_cache: dict[tuple[Point, Point | None, bool], list[Cell]] = {}
        self._corner_cache: dict[tuple, list[tuple[Cell, float, float]]] = {}
        #: How the caller draws one turn — `corner(came, node, nxt, first, last)` — so the
        #: ground it sweeps is checked as it will be drawn and reserved.
        #: None checks the straight lanes only.
        self.corner = None
        #: What, besides the three nodes, the drawing of a turn depends on: (squared ends,
        #: alongside at the start, alongside at the end). Part of the cache key.
        self.style: tuple[bool, bool, bool] = (False, False, False)
        #: Why the last plan returned None, for the caller to count once it gives up.
        self.failure = ""

    def _edge_cells(self, a: Point, b: Point) -> list[tuple[Cell, float, float]]:
        """Cells the edge sweeps on its own lane, with the metres along it each is covered."""
        key = (a, b)
        if key not in self._edge_cache:
            p, q = _right_of(a, b, self._lane)
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            self._edge_cache[key] = [(c, m_in, m_out) for c, (m_in, m_out) in sweep([p, q], [0.0, length], self._fp).items()]
        return self._edge_cache[key]

    def _corner_cells(
        self, came: Point, node: Point, nxt: Point, first: bool = False, last: bool = False
    ) -> list[tuple[Cell, float, float]]:
        """Cells the drawn turn at `node` sweeps, metres measured from where the node falls on it.

        The straight lanes stop at the node; the drawn path does not turn there but rounds the
        corner from a corner radius before it to one after, on a diagonal offset of its own —
        so reservations follow the drawn path to cover the swept corner. Negative metres are before the
        node, so a departure at `leave` covers them from just before it.
        """
        square, park_start, park_end = self.style
        key = (came, node, nxt, first and square, last and square, first and park_start, last and park_end)
        out = self._corner_cache.get(key)
        if out is None:
            out = []
            cross = (node[0] - came[0]) * (nxt[1] - node[1]) - (node[1] - came[1]) * (nxt[0] - node[0])
            if abs(cross) > 1e-6:
                drawn = self.corner(came, node, nxt, first, last)
                inner = drawn[1:-1]
                # A little of each leg either side, so the sweep carries the headings it
                # arrives and leaves on as well as the arc between them.
                ends = []
                for far, near in ((drawn[0], inner[0]), (drawn[-1], inner[-1])):
                    d = math.dist(far, near) or 1.0
                    u = min(1.0, CORNER_LEG_M / d)
                    ends.append((near[0] + (far[0] - near[0]) * u, near[1] + (far[1] - near[1]) * u))
                pts = [ends[0], *inner, ends[1]]
                arc = _arc(pts)
                at = _project(pts, arc, node, 0.0)
                out = [(c, m_in - at, m_out - at) for c, (m_in, m_out) in sweep(pts, arc, self._fp).items()]
            self._corner_cache[key] = out
        return out

    def ground(self, node: Point, came_from: Point | None, end: bool = False) -> list[Cell]:
        """The cells a vehicle stopped at `node` stands on (see `safe_intervals`).

        At a goal it pulls alongside (`style`), it stands across the spur it came in on.
        """
        alongside = end and self.style[2]
        key = (node, came_from, end, alongside)
        ground = self._ground_cache.get(key)
        if ground is None:
            if came_from is None:
                ground = rect_cells(node, 0.0, Footprint(self._fp.length, self._fp.length))
            else:
                at = node if end else _right_of(came_from, node, self._lane)[1]
                heading = _heading(came_from, node) + (math.pi / 2 if alongside else 0.0)
                ground = rect_cells(at, heading, self._fp)
            self._ground_cache[key] = ground
        return ground

    def safe_intervals(
        self, node: Point, owner: str, came_from: Point | None, after: int = 0, end: bool = False
    ) -> list[tuple[int, int]]:
        """When the ground a vehicle stopped at `node` would stand on is clear of everyone else.

        Arriving along an edge, that is its rectangle on its own lane, facing the way it came:
        a machine waiting at a pick-face node in an aisle leaves the other lane open, and one
        coming the other way passes it. Standing at its start, which way it faces is not known,
        so the ground is the square it could turn through. At the end of a move (`end`), it
        stands on the location itself: a drawn path keeps right between its ends, not at them.
        """
        ground = self.ground(node, came_from, end)
        until = self._table.until
        busy = [
            span
            for c in ground
            if until.get(c, -1) >= after or c in self._table.long
            for span in self._table.busy(c, after, FOREVER, owner)
        ]
        free: list[tuple[int, int]] = []
        t = after
        for s, e in _merge(busy):
            if s > t:
                free.append((t, s - 1))
            t = max(t, e + 1)
        free.append((t, FOREVER))
        return free

    def _blocked_departures(
        self, a: Point, b: Point, speed: float, lo: int, hi: int, owner: str,
        came: Point | None = None, first: bool = False, last: bool = False,
    ) -> list[tuple[int, int]]:
        """Departure times in [lo, hi] at which driving a→b would meet someone, merged.

        Having arrived at `a` from `came`, the turn drawn at `a` is part of the drive; `first`
        and `last` say whether `came` is the start and `b` the goal.
        """
        # `ReservationTable.busy`, inlined: this is the innermost loop of the whole planner.
        blocked: list[tuple[int, int]] = []
        short, long = self._table.cells, self._table.long
        until = self._table.until
        k = 1000 / speed
        back = SHORT_MS + 2 * MARGIN_MS
        cells = self._edge_cells(a, b)
        if came is not None and self.corner is not None:
            cells = cells + self._corner_cells(came, a, b, first, last)
        for cell, m_in, m_out in cells:
            o_in, o_out = int(m_in * k), int(m_out * k)
            lo_c, hi_c = lo + o_in, hi + o_out
            if until.get(cell, -1) < lo_c and cell not in long:
                continue
            spans = short.get(cell)
            if spans:
                for i in range(bisect.bisect_left(spans, (lo_c - back,)), len(spans)):
                    s, e, who = spans[i]
                    if s > hi_c:
                        break
                    if e >= lo_c and who != owner:
                        blocked.append((s - o_out, e - o_in))
            held = long.get(cell)
            if held:
                for s, e, who in held:
                    if s <= hi_c and e >= lo_c and who != owner:
                        blocked.append((s - o_out, e - o_in))
        return _merge(blocked) if blocked else blocked

    @staticmethod
    def _first_free(blocked: list[tuple[int, int]], lo: int, hi: int) -> int | None:
        t = lo
        for s, e in blocked:
            if e < t:
                continue
            if s > t:
                break
            t = e + 1
        return t if t <= hi else None

    def plan(
        self,
        owner: str,
        start: Point,
        goal: Point,
        depart_ms: int,
        speed: float,
        dwell_ms: int = 0,
        adjacency: dict[Point, list[tuple[Point, float]]] | None = None,
    ) -> TimedRoute | None:
        """The earliest-arriving timed route from `start` to `goal`, or None.

        The vehicle may wait at any node, including the one it starts on, for as long as that
        node stays safe; it arrives at `goal` in an interval that stays safe for `dwell_ms`.
        """
        if start == goal:
            return TimedRoute([start], [depart_ms], [depart_ms])
        adj = adjacency if adjacency is not None else self._adj
        speed_mpms = speed / 1000
        self.failure = ""
        start_free = [iv for iv in self.safe_intervals(start, owner, None) if iv[1] >= depart_ms]
        if start_free[0][0] > depart_ms:
            # Someone planned earlier crosses the ground this vehicle is standing on. It is
            # already here, so it cannot have avoided that; it may wait out the overlap and on
            # into the free time after it, and it is counted.
            self._table.overlapped_starts += 1
        start_free = [(depart_ms, start_free[0][1])]

        # Somewhere to stand at the goal for the work, from some direction, at some point
        # after leaving? If not — someone is parked there for good — say so now rather than
        # search the whole building to find out.
        if not any(
            e - max(s, depart_ms) >= dwell_ms
            for came in adj.get(goal, ())
            for s, e in self.safe_intervals(goal, owner, came[0], depart_ms, end=True)
        ):
            self.failure = "goal held"
            return None

        def h(p: Point) -> int:
            return int(math.hypot(goal[0] - p[0], goal[1] - p[1]) / speed_mpms)

        # A state is where the vehicle is, which way it came in, and which of that ground's
        # safe intervals it is in.
        Where = tuple[Point, Point | None]
        intervals: dict[Where, list[tuple[int, int]]] = {(start, None): start_free}
        best: dict[tuple[Where, int], int] = {((start, None), 0): depart_ms}
        parent: dict[tuple[Where, int], tuple[tuple[Where, int], int]] = {}
        pq: list[tuple[int, int, Point, Point | None, int]] = [(depart_ms + h(start), depart_ms, start, None, 0)]
        expansions = 0
        while pq:
            f, g, node, came, iv = heapq.heappop(pq)
            here = (node, came)
            if g > best.get((here, iv), FOREVER):
                continue
            end = intervals[here][iv][1]
            if node == goal and end - g >= dwell_ms:
                return self._route((here, iv), g, parent, best)
            expansions += 1
            self._table.expansions += 1
            if expansions > MAX_EXPANSIONS:
                self.failure = "search budget"
                return None
            for nxt, metres in adj.get(node, ()):
                # A dead end — a location on its spur — is only worth entering if it is the
                # goal. Every pick face is one, and A* was trying each on the way past.
                if nxt != goal and len(adj.get(nxt, ())) == 1:
                    continue
                travel = max(1, int(metres / speed_mpms))
                there = (nxt, node)
                if there not in intervals:
                    intervals[there] = self.safe_intervals(nxt, owner, node, depart_ms, end=nxt == goal)
                blocked: list[tuple[int, int]] | None = None
                for j, (s, e) in enumerate(intervals[there]):
                    lo = max(g, s - travel)
                    hi = min(end, e - travel)
                    if lo > hi:
                        continue
                    if blocked is None:
                        blocked = self._blocked_departures(node, nxt, speed, g, end, owner, came, came == start, nxt == goal)
                    leave = self._first_free(blocked, lo, hi)
                    if leave is None:
                        continue
                    arrive = leave + travel
                    if arrive < best.get((there, j), FOREVER):
                        best[(there, j)] = arrive
                        parent[(there, j)] = ((here, iv), leave)
                        heapq.heappush(pq, (arrive + h(nxt), arrive, nxt, node, j))
        self.failure = "no route"
        return None

    @staticmethod
    def _route(state, arrive, parent, best) -> TimedRoute:
        nodes, arrives, departs = [state[0][0]], [arrive], [arrive]
        while state in parent:
            prev, leave = parent[state]
            nodes.append(prev[0][0])
            arrives.append(best[prev])
            departs.append(leave)
            state = prev
        nodes.reverse()
        arrives.reverse()
        departs.reverse()
        # The last node is arrived at, not left; its departure is whatever comes next.
        departs[-1] = arrives[-1]
        return TimedRoute(nodes, arrives, departs)


def timed_points(route: TimedRoute) -> tuple[list[Point], list[int]]:
    """A route as a polyline and a timeline: a wait at a node is that node twice."""
    points: list[Point] = []
    times: list[int] = []
    for node, arrive, depart in zip(route.nodes, route.arrive, route.depart):
        points.append(node)
        times.append(arrive)
        if depart > arrive:
            points.append(node)
            times.append(depart)
    return points, times


def conflicts(table: ReservationTable) -> list[tuple[Cell, str, str]]:
    """Cells two owners cover at once, margins excluded. Empty is the whole point."""
    out = []
    for cell in set(table.cells) | set(table.long):
        spans = sorted(table.cells.get(cell, []) + table.long.get(cell, []))
        for i, (s1, e1, a) in enumerate(spans):
            for s2, e2, b in spans[i + 1 :]:
                if s2 > e1:
                    break
                if a != b and s2 + MARGIN_MS < e1 - MARGIN_MS:
                    out.append((cell, a, b))
    return out


# -- from a plan to what is drawn --------------------------------------------------------------


def _arc(points: Sequence[Point]) -> list[float]:
    out = [0.0]
    for i in range(1, len(points)):
        out.append(out[-1] + math.dist(points[i - 1], points[i]))
    return out


def _project(points: Sequence[Point], arc: Sequence[float], p: Point, from_arc: float) -> float:
    """Arc position of the nearest point to `p` on the polyline, at or beyond `from_arc`."""
    best, best_d = from_arc, math.inf
    for i in range(1, len(points)):
        if arc[i] < from_arc:
            continue
        a, b = points[i - 1], points[i]
        seg = arc[i] - arc[i - 1]
        u = 0.0 if seg < 1e-9 else max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / (seg * seg)))
        s = max(from_arc, arc[i - 1] + u * seg)
        d = math.dist(p, (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
        if d < best_d - 1e-9:
            best, best_d = s, d
    return best


def _at_arc(points: Sequence[Point], arc: Sequence[float], s: float) -> Point:
    for i in range(1, len(points)):
        if arc[i] >= s:
            seg = arc[i] - arc[i - 1]
            u = 0.0 if seg < 1e-9 else (s - arc[i - 1]) / seg
            a, b = points[i - 1], points[i]
            return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
    return points[-1]


def retime(route: TimedRoute, drawn: Sequence[Point]) -> tuple[list[Point], list[int]]:
    """The drawn polyline, with each of the plan's waits placed on it, and a time per vertex.

    Each graph node is found on the drawn path (which keeps right and rounds its corners, so
    it passes near the nodes rather than through them). Between two nodes the drawn path is
    walked evenly from the time the vehicle leaves one to the time it reaches the next; at a
    node it waits at, the point is there twice.
    """
    arc = _arc(drawn)
    marks = [0.0]
    for node in route.nodes[1:-1]:
        marks.append(_project(drawn, arc, node, marks[-1]))
    marks.append(arc[-1])
    items: list[tuple[float, int, Point, int]] = []  # (arc, order, point, time)
    for i, s in enumerate(arc):
        # The earliest node pair this point lies between: where several nodes share an arc
        # position (a short spur at the start projects onto 0), the point is at the first of
        # them, and gets its time.
        k = min(max(0, bisect.bisect_left(marks, s) - 1), len(marks) - 2)
        span = marks[k + 1] - marks[k]
        leave, reach = route.depart[k], route.arrive[k + 1]
        u = 0.0 if span < 1e-9 else min(1.0, max(0.0, (s - marks[k]) / span))
        items.append((s, 1, drawn[i], int(round(leave + (reach - leave) * u))))
    for k, (s, arrive, depart) in enumerate(zip(marks, route.arrive, route.depart)):
        if depart > arrive and k < len(marks) - 1:
            p = _at_arc(drawn, arc, s)
            items.append((s, 0, p, arrive))
            items.append((s, 2, p, depart))
    # By place, then by time: times only ever increase along a route, so where a wait and a
    # drawn vertex share an arc position (a node that projects onto the start), the earlier
    # moment comes first. Ordering by kind first put a later node's wait ahead of the start.
    items.sort(key=lambda it: (it[0], it[3], it[1]))
    points = [it[2] for it in items]
    times: list[int] = []
    for it in items:
        times.append(max(it[3], times[-1]) if times else it[3])
    return points, times


@dataclass
class Traffic:
    """The planner as the generator uses it: plan, draw, reserve, and hold where it stops."""

    adjacency: dict[Point, list[tuple[Point, float]]]
    lane_offset: float
    table: ReservationTable = field(default_factory=ReservationTable)
    _planners: dict[Footprint, Planner] = field(default_factory=dict)
    #: Where each vehicle is standing and since when, so its hold ends when it moves off.
    _standing: dict[str, tuple[Point, float, Footprint, int]] = field(default_factory=dict)
    planned: int = 0
    _swept: dict = field(default_factory=dict)
    #: Why the last `drive` returned None.
    failure: str = ""
    #: Called with a vehicle's id when it moves off where it stood.
    on_leave: object = None

    def drive(
        self,
        owner: str,
        fp: Footprint,
        start: Point,
        goal: Point,
        depart_ms: int,
        speed: float,
        draw,
        shortest: Sequence[Point] | None = None,
        detour: bool = True,
        corner=None,
        style: tuple[bool, bool, bool] = (False, False, False),
        lane: float | None = None,
    ) -> tuple[list[Point], list[int]] | None:
        """Plan, draw and reserve a move; None means the caller moves it unplanned.

        `draw` turns a list of graph nodes into the polyline the app will draw, which is the
        caller's business (lanes, corners). Returned times are absolute milliseconds. A plan
        that fails changes nothing — the vehicle still holds where it stands — and the caller
        counts it (`planner_failure`) if it then moves unplanned.
        """
        # One planner per footprint and lane: a unit's lane is part of the ground it covers.
        lane_m = self.lane_offset if lane is None else lane
        planner = self._planners.setdefault((fp, lane_m), Planner(self.adjacency, self.table, fp, lane_m))
        # One turn as drawn, for the planner to check (see `Planner.corner`); by default the
        # turn is drawn as a three-node route.
        planner.corner = corner or (lambda came, node, nxt, first, last: draw([came, node, nxt]))
        planner.style = style
        route = self._route(planner, owner, start, goal, depart_ms, speed, shortest, detour)
        if route is None or len(route.nodes) < 2:
            self.failure = planner.failure or ("no route" if detour else "waiting on the way")
            return None
        points, times = retime(route, draw(route.nodes))
        self._leave(owner, times[0])
        self.table.reserve(owner, points, times, fp)
        self.stand(owner, points[-1], _heading(points[-2], points[-1]) if len(points) > 1 else 0.0, fp, times[-1])
        self.planned += 1
        return points, times

    def _route(self, planner, owner, start, goal, depart_ms, speed, shortest, detour) -> TimedRoute | None:
        route = None
        if shortest is not None and len(shortest) >= 2:
            # SIPP along the shortest route alone — its corners are where a vehicle waits —
            # and the whole graph only if that would mean a long wait.
            chain: dict[Point, list[tuple[Point, float]]] = {}
            for a, b in zip(shortest, shortest[1:]):
                chain.setdefault(a, []).append((b, math.dist(a, b)))
                chain.setdefault(b, []).append((a, math.dist(a, b)))
            route = planner.plan(owner, start, goal, depart_ms, speed, STAYS_MS, adjacency=chain)
            free_flow = sum(math.dist(a, b) for a, b in zip(shortest, shortest[1:])) / speed * 1000
            if route is not None and route.end_ms - depart_ms > free_flow + DETOUR_AFTER_MS:
                route = None
        if route is None and detour:
            route = planner.plan(owner, start, goal, depart_ms, speed, STAYS_MS)
        return route

    def standing_on(self, owner: str, fp: Footprint, points: Sequence[Point]) -> list[str]:
        """Who stands, open-ended, on ground a vehicle driving `points` would cover.

        Only open-ended holds: a vehicle at work there will move on by itself; one standing
        idle may never, and is the one worth asking to clear the way.
        """
        if len(points) < 2 or not self.table.long:
            return []
        key = (tuple(points[0]), tuple(points[-1]), len(points), fp)
        cells = self._swept.get(key)
        if cells is None:
            cells = self._swept[key] = list(sweep(points, list(range(len(points))), fp))
        long = self.table.long
        out: set[str] = set()
        for cell in cells:
            for _, e, who in long.get(cell, ()):
                if who != owner and e >= FOREVER:
                    out.add(who)
        return sorted(out)

    def record(self, owner: str, fp: Footprint, points: Sequence[Point], times: Sequence[int]) -> None:
        """Reserve a move that was not planned — it drives as it would have alone — so that
        everything planned after it goes round it, and hold where it stops."""
        self._leave(owner, times[0])
        if len(points) < 2:
            return
        self.table.reserve(owner, points, times, fp)
        self.stand(owner, points[-1], _heading(points[-2], points[-1]), fp, times[-1])

    def _leave(self, owner: str, at: int) -> None:
        """The vehicle moves off at `at`: its standing hold ends there, and anyone waiting
        for it to go is told."""
        standing = self._standing.pop(owner, None)
        if standing:
            where, heading, sfp, since = standing
            self.table.release(owner, where, heading, sfp, since, at)
        if self.on_leave is not None:
            self.on_leave(owner)

    def stand(self, owner: str, at: Point, heading: float, fp: Footprint, since: int) -> None:
        """Hold the ground a vehicle stands on from `since` until it next moves.

        Open-ended, and cut short by the vehicle's next move. Planned in
        time order, a move is planned at the instant it departs, so every hold is released
        before anything could need to know its end. When the generator planned ahead, the
        end of a hold was not known when the moves around it were planned: an open-ended
        hold made them give up and drive through, and a guessed one was wrong both ways.
        """
        self.table.hold(owner, at, heading, fp, since)
        self._standing[owner] = (at, heading, fp, since)

    def standing(self, owner: str) -> bool:
        """Whether the vehicle holds the ground it stands on now."""
        return owner in self._standing

    def step_off(self, owner: str, at: int) -> None:
        """A person leaves the floor at `at` without a move, for a break or for the day: the
        ground they stood on is free, and anyone waiting for them to go is told. Their next
        move, or `stand`, puts them back."""
        self._leave(owner, at)
