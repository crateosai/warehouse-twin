"""Traffic without collisions.

Phase 1 is the contract: a motion event may say when it is at each vertex of its path, and
the invariant gate refuses a timeline the path cannot be walked by.
"""

from __future__ import annotations

import validate


def _event(timeline, path=None, dur=10):
    path = path or [[0, 0, 0], [1, 0, 0]]
    return {"id": "E1", "type": "PICK_MOVE", "durMs": dur, "payload": {"path": path, "timeline": timeline}}


def test_a_walkable_timeline_passes_and_no_timeline_is_not_checked():
    assert validate._timelines([_event([0, 10])]) == []
    assert validate._timelines([{"id": "E2", "type": "PICK_MOVE", "durMs": 5, "payload": {}}]) == []


def test_a_timeline_the_path_cannot_be_walked_by_is_refused():
    corner = [[0, 0, 0], [1, 0, 0], [1, 0, 0]]
    bad = [
        _event([0]),  # one entry for two vertices
        _event([3, 10]),  # does not start at the event
        _event([0, 11, 10], corner, dur=10),  # goes back
        _event([0, 9]),  # ends before the event does
    ]
    problems = validate._timelines(bad)
    assert len(problems) == 4, problems


# -- the planner ------------------------------------------------------------------------------

import math

import traffic
from traffic import Footprint, Planner, ReservationTable, conflicts, timed_points

FORKLIFT = Footprint(2.4, 1.15)
SPEED = 2.5  # m/s: 10 m in 4 s


def _graph(edges):
    adj = {}
    for a, b in edges:
        w = math.dist(a, b)
        adj.setdefault(a, []).append((b, w))
        adj.setdefault(b, []).append((a, w))
    return adj


def _line(n=5, step=10.0):
    """An east-west corridor, nodes every `step` metres."""
    pts = [(i * step, 0.0) for i in range(n)]
    return _graph(zip(pts, pts[1:])), pts


def _drive(table, planner, owner, start, goal, depart, dwell=0):
    route = planner.plan(owner, start, goal, depart, SPEED, dwell)
    assert route is not None
    pts, times = timed_points(route)
    table.reserve(owner, pts, times, FORKLIFT)
    return route


def test_alone_it_drives_straight_there_at_speed():
    adj, pts = _line()
    table = ReservationTable()
    route = _drive(table, Planner(adj, table, FORKLIFT, 0.0), "A", pts[0], pts[-1], 0)
    assert route.end_ms == 16_000
    assert route.depart[:-1] == route.arrive[:-1]  # no waits


def test_head_on_in_a_narrow_corridor_one_of_them_waits():
    # A single lane: nowhere to pass, so B, starting beyond A's destination, must not come in
    # until A has arrived and gone.
    adj, pts = _line(6)
    table = ReservationTable()
    planner = Planner(adj, table, FORKLIFT, 0.0)
    _drive(table, planner, "A", pts[0], pts[4], 0)
    b = _drive(table, planner, "B", pts[5], pts[0], 0)
    # Free-flow B takes 20 s. It may set off early, but it cannot reach 40 m before A has
    # finished there (16 s), and from there it is 16 s more.
    assert b.end_ms >= 16_000 + 16_000
    assert b.depart[0] > 0
    assert conflicts(table) == []


def test_head_on_in_a_two_lane_aisle_they_pass():
    # Keep-right lanes 0.85 m either side: the machines clear by 0.55 m and nobody waits,
    # though every node in between is a place either could have been made to stop.
    adj, pts = _line(9, 5.0)
    table = ReservationTable()
    planner = Planner(adj, table, FORKLIFT, 0.85)
    a = planner.plan("A", pts[0], pts[-1], 0, SPEED)
    lane_a = [(x, z - 0.85) for x, z in timed_points(a)[0]]  # right of eastbound is -z
    table.reserve("A", lane_a, timed_points(a)[1], FORKLIFT)
    b = planner.plan("B", pts[-1], pts[0], 0, SPEED)
    assert b.end_ms == 16_000
    lane_b = [(x, z + 0.85) for x, z in timed_points(b)[0]]
    table.reserve("B", lane_b, timed_points(b)[1], FORKLIFT)
    assert conflicts(table) == []


def test_crossing_at_an_intersection_one_gives_way():
    c = (20.0, 0.0)
    ew = [(0.0, 0.0), (10.0, 0.0), c, (30.0, 0.0), (40.0, 0.0)]
    ns = [(20.0, -20.0), (20.0, -10.0), c, (20.0, 10.0), (20.0, 20.0)]
    adj = _graph(list(zip(ew, ew[1:])) + list(zip(ns, ns[1:])))
    table = ReservationTable()
    planner = Planner(adj, table, FORKLIFT, 0.0)
    _drive(table, planner, "A", ew[0], ew[-1], 0)
    b = _drive(table, planner, "B", ns[0], ns[-1], 0)
    assert b.end_ms > 16_000
    assert conflicts(table) == []


def test_a_follower_never_closes_on_the_machine_ahead():
    # A crawls off from the second node; B, at full speed from the first, would run into it.
    adj, pts = _line()
    table = ReservationTable()
    slow = planner_a = Planner(adj, table, FORKLIFT, 0.0)
    a = slow.plan("A", pts[1], pts[-1], 0, SPEED / 2)
    table.reserve("A", *timed_points(a), FORKLIFT)
    b = Planner(adj, table, FORKLIFT, 0.0).plan("B", pts[0], pts[-1], 0, SPEED)
    table.reserve("B", *timed_points(b), FORKLIFT)
    assert b.end_ms > a.end_ms
    assert conflicts(table) == []


def test_it_goes_round_a_long_blockage_when_that_is_sooner():
    # Two ways from S to G: straight through M (20 m), or round by N (about 28 m).
    s, m, g, n = (0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (10.0, 10.0)
    adj = _graph([(s, m), (m, g), (s, n), (n, g)])
    table = ReservationTable()
    table.hold("parked", m, 0.0, FORKLIFT, 0, 600_000)
    route = _drive(table, Planner(adj, table, FORKLIFT, 0.0), "B", s, g, 0)
    assert n in route.nodes and m not in route.nodes
    assert route.end_ms < 20_000
    assert conflicts(table) == []


def test_it_waits_out_a_short_blockage_rather_than_detour():
    s, m, g, n = (0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (10.0, 60.0)
    adj = _graph([(s, m), (m, g), (s, n), (n, g)])
    table = ReservationTable()
    table.hold("passing", m, 0.0, FORKLIFT, 0, 3_000)
    route = _drive(table, Planner(adj, table, FORKLIFT, 0.0), "B", s, g, 0)
    assert n not in route.nodes
    assert route.end_ms > 8_000
    assert conflicts(table) == []


def test_it_does_not_arrive_where_it_cannot_stay_for_its_task():
    adj, pts = _line(3)
    table = ReservationTable()
    table.hold("other", pts[-1], 0.0, FORKLIFT, 10_000, 20_000)
    route = _drive(table, Planner(adj, table, FORKLIFT, 0.0), "B", pts[0], pts[-1], 0, dwell=5_000)
    # Free-flow arrival is 8 s, but it could only stay 2 s before the other arrives.
    assert route.end_ms >= 20_000


def test_a_wait_lands_on_the_drawn_path_at_its_node_and_the_timeline_fits_the_contract():
    from routing import keep_right, round_corners

    nodes = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (20.0, 10.0)]
    route = traffic.TimedRoute(nodes, [1000, 5000, 12000, 16000], [2000, 8000, 12000, 16000])
    drawn = round_corners(keep_right(nodes, 0.85), radius=1.4)
    points, times = traffic.retime(route, drawn)
    assert len(points) == len(times)
    assert times[0] == 1000 and times[-1] == 16000
    assert all(b >= a for a, b in zip(times, times[1:]))
    # The 3 s wait at the first corner is a point held still for 3 s, within a metre of the node.
    held = [(points[i], times[i + 1] - times[i]) for i in range(len(points) - 1) if points[i] == points[i + 1] and times[i + 1] > times[i]]
    assert any(d == 3000 and math.dist(p, (10.0, 0.0)) < 1.5 for p, d in held)
    assert any(d == 1000 and p == (0.0, 0.0) for p, d in held)  # and the one at the start


def test_a_short_spur_at_the_start_does_not_move_the_start_time():
    # A 0.2 m spur from the location onto the corridor projects onto the very start of the
    # drawn path; the start is still the moment the move begins. (Found generating seed 42:
    # every EQUIPMENT_PARK timeline began at 75 ms.)
    nodes = [(0.0, 0.0), (0.0, 0.2), (10.0, 0.2)]
    route = traffic.TimedRoute(nodes, [5000, 5080, 9080], [5000, 5080, 9080])
    points, times = traffic.retime(route, nodes)
    assert times[0] == 5000 and times[-1] == 9080


def test_it_does_not_stop_where_someone_planned_earlier_will_drive_through():
    # Someone planned earlier crosses the goal at 20-22 s. Free flow arrives at 8 s — and
    # then stands there, held until it next moves, in their way.
    adj, pts = _line(3)
    t = traffic.Traffic(adj, 0.0)
    t.table.reserve("earlier", [(20.0, -5.0), (20.0, 5.0)], [20_000, 22_000], FORKLIFT)
    points, times = t.drive("B", FORKLIFT, pts[0], pts[-1], 0, SPEED, lambda n: list(n))
    assert times[-1] >= 22_000
    assert [c for c in conflicts(t.table) if "earlier" in c[1:]] == []


def _corner_case(monkeypatch=None):
    """A machine turning left at a corner, and another standing where only the drawn turn
    reaches: the straight keep-right lanes pass it, the rounded corner cuts across it."""
    from routing import keep_right, round_corners, simplify

    s, c, g = (0.0, 0.0), (10.0, 0.0), (10.0, 10.0)
    t = traffic.Traffic(_graph([(s, c), (c, g)]), 0.85)
    t.table.hold("other", (9.25, 1.5), math.pi / 2, FORKLIFT, 0, 30_000)
    if monkeypatch is not None:
        monkeypatch.setattr(Planner, "_corner_cells", lambda self, *a: [])
    drawn = t.drive("A", FORKLIFT, s, g, 0, SPEED, lambda n: round_corners(keep_right(simplify(n), 0.85), radius=1.4))
    return drawn, [x for x in conflicts(t.table) if "other" in x[1:]]


def test_the_plan_checks_the_ground_its_drawn_corner_sweeps():
    (points, times), clashes = _corner_case()
    assert clashes == []
    # It waited for the standing machine rather than cut the corner through it.
    assert times[-1] > 30_000


def test_without_the_corner_sweep_the_drawn_turn_cuts_through(monkeypatch):
    # The vacuity check: the straight lanes alone say the way is clear, and it is not.
    _, clashes = _corner_case(monkeypatch)
    assert clashes
