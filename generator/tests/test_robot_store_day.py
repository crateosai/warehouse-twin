"""Robot-assisted picking on a day of store routes: the study's robot arm.

The day is released by truck and worked in shifts, on the labor standards file the cart and
shuttle arms name. The first tests read one small day generated the way a study day is,
through the generator's own entry point and its invariant gate. The rest take the rules one at
a time, so a rule the small day happens not to reach is still checked.
"""

import contextlib
import dataclasses
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest
import simpy

import config as config_mod
import demand as demand_mod
import facility as fac_mod
import generate as gen
import shifts as shifts_mod
import sim as sim_mod
import traffic
from flows import amr as amr_flow
from flows import release as release_flow

STUDIES = Path(__file__).resolve().parent.parent / "studies"
HOUR_MS = 3_600_000
MINUTE_MS = 60_000


def _study(config: str, scenario: str) -> config_mod.SimulationConfig:
    return config_mod.load_scenario(STUDIES / scenario, baseline=config_mod.load_config(STUDIES / config))


#: Every change to the bay a robot counts at during the fixture day, in order: (robot, the bay,
#: or None when it stops counting there, when).
STOPS: list[tuple[str, str | None, int]] = []


class _Stops(dict):
    """The robots' stops (`amr._stops`), writing each change to `STOPS`."""

    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx

    def __setitem__(self, robot: str, bay: str) -> None:
        STOPS.append((robot, bay, self.ctx.now))
        super().__setitem__(robot, bay)

    def __delitem__(self, robot: str) -> None:
        STOPS.append((robot, None, self.ctx.now))
        super().__delitem__(robot)


def _recorded_stops(ctx) -> dict:
    if not hasattr(ctx, "_amr_stops"):
        ctx._amr_stops = _Stops(ctx)
    return ctx._amr_stops


#: Every call for a person during the fixture day: (their role, the call's ``look_again``, None
#: where the caller left it out).
CALLS: list[tuple[str, bool | None]] = []
_call_a_person = amr_flow._person


def _recorded_call(ctx, role, stand, **how):
    CALLS.append((role, how.get("look_again")))
    return (yield from _call_a_person(ctx, role, stand, **how))


@pytest.fixture(scope="session")
def robot_store_day(tmp_path_factory):
    """One small day of the robot arm: the study's config and scenario with fewer stores,
    trucks, robots and people, written by the generator after its invariant gate passed."""
    root = tmp_path_factory.mktemp("robot-store-day")
    cfg = json.loads((STUDIES / "asrs-amr.json").read_text())
    scenario = json.loads((STUDIES / "asrs-amr.robots.json").read_text())
    cfg["world"]["orders"] = 18
    cfg["world"]["demand"].update(routes=1, departures_per_route=3)
    cfg["policy"]["shifts"]["late_crew"] = {
        "zone_pickers": 5, "inductors": 1, "replen_trucks": 1, "palletizers": 1, "shippers": 1, "loaders": 1,
    }
    scenario["policy"]["roster"].update(robots=6, zone_pickers=10, inductors=2, replen_trucks=2)
    (root / "config.json").write_text(json.dumps(cfg))
    (root / "scenario.json").write_text(json.dumps(scenario))
    del STOPS[:], CALLS[:]
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(amr_flow, "_stops", _recorded_stops)
            patch.setattr(amr_flow, "_person", _recorded_call)
            code = gen.main([
                "--quiet", "--seed", "7", "--config", str(root / "config.json"),
                "--scenario", str(root / "scenario.json"), "--out", str(root / "bundle"),
            ])
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())
    assert code == 0, "the generator's invariant gate refused the day"

    def read(name: str):
        with gzip.open(root / "bundle" / name, "rt") as stream:
            return json.load(stream)

    meta = json.loads((root / "bundle" / "meta.json").read_text())
    return meta, read("master.json.gz"), read("events.json.gz"), read("handling.json.gz")


def _picks(events):
    return [e for e in events if e["type"] == "PICK_CONFIRM"]


def test_a_robot_store_day_is_released_by_truck_and_every_truck_leaves_complete(robot_store_day):
    _, master, events, _ = robot_store_day
    trucks = set(master["trucks"])
    assert len(trucks) == 3
    released = [e["payload"]["truckId"] for e in events if e["type"] == "WAVE_RELEASE"]
    assert sorted(released) == sorted(trucks), "each truck is its own wave, released once"
    left = {e["payload"]["truckId"]: e for e in events if e["type"] == "TRUCK_DEPART" and e["payload"].get("truckId")}
    assert set(left) == trucks
    for truck, e in left.items():
        assert e["payload"]["complete"], truck
        assert e["ts"] >= e["payload"]["scheduledDepart"] == master["trucks"][truck]["departs"]


def test_every_line_of_a_store_order_is_picked_into_a_robots_carton(robot_store_day):
    _, master, events, _ = robot_store_day
    picks = _picks(events)
    assert picks and all(e["payload"].get("robot") and e["actorId"].startswith("ZP-") for e in picks)
    lines = {line["id"]: line for order in master["orders"].values() for line in order["lines"]}
    picked: dict[str, int] = defaultdict(int)
    for e in picks:
        picked[e["refs"]["orderLineId"]] += e["payload"]["qty"]
    short = {e["refs"]["orderLineId"] for e in picks if e["payload"].get("exception")}
    assert set(picked) == set(lines)
    assert all(picked[line] == lines[line]["qty"] for line in lines if line not in short)
    cartons: dict[str, set] = defaultdict(set)
    for e in picks:
        cartons[e["refs"]["orderId"]].add(e["refs"]["lpn"])
    assert max(len(lpns) for lpns in cartons.values()) > 1, "a store order runs to more than one carton"


def test_a_line_split_over_two_cartons_confirms_in_parts(robot_store_day):
    _, _, events, _ = robot_store_day
    parts: dict[str, list] = defaultdict(list)
    for e in sorted(_picks(events), key=lambda e: e["refs"]["taskId"]):
        parts[e["refs"]["orderLineId"]].append(e)
    split = {line: es for line, es in parts.items() if len(es) > 1}
    assert split, "the day splits a line, so the check compared something"
    for line, es in parts.items():
        assert [e["refs"]["taskId"] for e in es] == [f"PCK-{line}"] + [f"PCK-{line}.{n}" for n in range(1, len(es))]
        # Every part but the last says more of its line is to come.
        last = max(es, key=lambda e: e["ts"])
        assert all(bool(e["payload"].get("part")) == (e is not last) for e in es), line
        assert len({e["refs"]["lpn"] for e in es}) == len(es)


def test_a_pick_into_a_robot_takes_the_standards_files_time(robot_store_day):
    _, _, events, _ = robot_store_day
    times = _study("asrs-amr.json", "asrs-amr.robots.json").policy.times
    low, high = times.amr_pick_ms
    for e in _picks(events):
        if e["payload"].get("exception"):
            continue
        first_unit = e["payload"]["handleMs"] - times.cart_unit_ms * (e["payload"]["qty"] - 1)
        assert low <= first_unit <= high, e["id"]
    for kind, (low, high) in (("AMR_INDUCT", times.induct_ms), ("AMR_DROPOFF", times.unload_ms)):
        handovers = [e for e in events if e["type"] == kind]
        assert handovers
        for e in handovers:
            cartons = len(e["payload"]["cartons"])
            assert low * cartons <= e["durMs"] <= high * cartons, e["id"]


def test_robots_work_no_shift(robot_store_day):
    meta, master, _, _ = robot_store_day
    robots = [rid for rid, res in master["resources"].items() if res["role"] == "ROBOT"]
    people = meta["shifts"]["people"]
    assert len(robots) == 6 and not set(robots) & set(people)
    assert all("robots" not in crew for crew in meta["shifts"]["crew"].values())
    for role, heads in (("ZONE_PICKER", 10), ("INDUCTOR", 2)):
        on = [p for p in people.values() if p["role"] == role]
        assert len(on) == heads and {p["shift"] for p in on} == {"early", "late"}


def test_an_inductor_works_their_own_station_and_only_while_their_shift_is_on(robot_store_day):
    meta, _, events, handling = robot_store_day
    people = meta["shifts"]["people"]
    last_end = max(p["end"] for p in people.values() if p["role"] == "INDUCTOR")
    handovers = [e for e in events if e["type"] in ("AMR_INDUCT", "AMR_DROPOFF")]
    assert {e["actorId"] for e in handovers} == {"IN-01", "IN-02"}, "both stations take robots in the day"
    for e in handovers:
        # Inductor n keeps station n: nobody reaches a station's stand but across its robot's point.
        assert e["toLoc"] == f"AMR-STATION-{int(e['actorId'].rsplit('-', 1)[1])}-OP", e["id"]
    rows = [row for row in handling if row["type"] in ("INDUCT", "DROPOFF")]
    assert len(rows) == len(handovers)
    for row in rows:
        # Called in their shift's hours. The last shift's inductor works on past its end.
        inductor, called = people[row["operatorId"]], row["assignedTs"]
        assert inductor["start"] <= called and (called < inductor["end"] or inductor["end"] == last_end), row["id"]


def test_a_zone_is_picked_by_its_own_associates_while_one_of_them_is_at_work(robot_store_day):
    meta, master, events, handling = robot_store_day
    people = meta["shifts"]["people"]
    picks = _picks(events)
    zones = sorted({e["payload"]["zone"] for e in picks})
    assert len(zones) > 1, "the day reaches more than one zone"
    associates = sorted(rid for rid, res in master["resources"].items() if res["role"] == "ZONE_PICKER")
    own = {rid: zones[i % len(zones)] for i, rid in enumerate(associates)}
    called = {row["id"]: row["assignedTs"] for row in handling if row["type"] == "PICK"}

    def at_work(rid: str, at: int) -> bool:
        person = people[rid]
        gaps = [g for g in person["gaps"] if "start" in g]
        return person["start"] <= at < person["end"] and not any(g["start"] <= at < g["end"] for g in gaps)

    for e in picks:
        zone = e["payload"]["zone"]
        if own[e["actorId"]] != zone:
            at = called[e["refs"]["taskId"]]
            assert not any(at_work(rid, at) for rid in associates if own[rid] == zone), e["id"]


def _cell_calls(robot_store_day):
    """Every pick of the day with the cell it was in when its associate was called: (pick, the
    zone's associates on shift then in id order, which of them keeps the cell, when called)."""
    meta, master, events, handling = robot_store_day
    people = meta["shifts"]["people"]
    associates = sorted(rid for rid, res in master["resources"].items() if res["role"] == "ZONE_PICKER")
    called = {row["id"]: row["assignedTs"] for row in handling if row["type"] == "PICK"}
    fac_mod.use_profile("cart")
    try:
        zones = fac_mod.amr_zone_count()
        (faces,) = fac_mod.amr_sections()[0]
    finally:
        fac_mod.use_profile("standard")
    own = {rid: i % zones for i, rid in enumerate(associates)}
    last_end = max(people[rid]["end"] for rid in associates)
    out = []
    for e in _picks(events):
        at, zone = called[e["refs"]["taskId"]], e["payload"]["zone"] - 1
        on = lambda rid: people[rid]["start"] <= at < people[rid]["end"]  # noqa: E731
        crew = [rid for rid in associates if own[rid] == zone and on(rid)]
        if not crew and at >= last_end:
            # Past every shift's end the last shift works on.
            crew = [rid for rid in associates if own[rid] == zone and people[rid]["end"] == last_end]
        # The bay's place along its zone: its face from the zone's front, the east side first.
        bay = e["fromLoc"].split("-S")[0]
        place = 2 * faces.index(int(bay[4:])) + (0 if bay[3] == "E" else 1)
        out.append((e, crew, place * len(crew) // (2 * len(faces)) if crew else None, at))
    return out


def _standing(events):
    """Where an associate stands at a time: the stand their last walk ended at by then."""
    walks = defaultdict(list)
    for e in events:
        if e["type"] == "PICK_MOVE" and e["actorId"].startswith("ZP-"):
            walks[e["actorId"]].append(e)

    def at(rid: str, when: int) -> str | None:
        mine = walks[rid]
        done = [e for e in mine if e["ts"] + e["durMs"] <= when]
        return done[-1]["toLoc"] if done else (mine[0]["fromLoc"] if mine else None)

    return at


def test_an_associate_keeps_to_their_cell_and_a_neighbour_steps_in_only_while_they_are_busy(robot_store_day):
    meta, _, events, handling = robot_store_day
    people = meta["shifts"]["people"]
    standing = _standing(events)

    def at_work(rid: str, at: int) -> bool:
        gaps = [g for g in people[rid]["gaps"] if "start" in g]
        return not any(g["start"] <= at < g["end"] for g in gaps)

    # Each associate's stops: from the call to the last pick of the stop.
    stops: dict[str, dict[int, int]] = defaultdict(dict)
    for row in handling:
        if row["type"] == "PICK":
            spans = stops[row["operatorId"]]
            spans[row["assignedTs"]] = max(spans.get(row["assignedTs"], 0), row["endTs"])

    shared, helped = set(), 0
    for e, crew, cell, at in _cell_calls(robot_store_day):
        if not crew:
            continue  # a zone no one on shift keeps is anyone's
        keeper, picker = crew[cell], e["actorId"]
        if len(crew) > 1 and picker == keeper:
            shared.add((e["payload"]["zone"], cell))
        if picker == keeper:
            continue
        if not at_work(keeper, at):
            # On a break, their cell is the zone's other associates' before it is anyone's.
            others = [rid for rid in crew if rid != keeper and at_work(rid, at)]
            assert not others or picker in others, e["id"]
            continue
        if standing(picker, at) == e["fromLoc"].split("-S")[0] + "-ZP":
            continue  # already standing at the bay the robot came to, they pick for it
        # At work: only the associate of the cell next to it steps in, and only while the
        # keeper has a robot of their own in hand.
        assert picker in crew and abs(crew.index(picker) - cell) == 1, f"{e['id']}: {picker} picked in {keeper}'s cell"
        assert any(start <= at <= end for start, end in stops[keeper].items()), f"{e['id']}: {keeper} stood free"
        helped += 1
    zones = {zone for zone, _ in shared}
    assert zones and all({(zone, 0), (zone, 1)} <= shared for zone in zones), (
        "while both shifts are on, a zone's two associates each pick in a cell of their own"
    )
    assert helped, "the day has a neighbour stepping in, so the check compared something"


def test_no_associate_is_called_to_a_bay_another_stands_free_at(robot_store_day):
    """Whoever stands free at the bay a robot comes to picks for it. The cell's own associate,
    called from elsewhere, stood waiting for that stand to clear with the robot beside it."""
    meta, master, events, handling = robot_store_day
    people = meta["shifts"]["people"]
    associates = sorted(rid for rid, res in master["resources"].items() if res["role"] == "ZONE_PICKER")
    standing = _standing(events)
    stops: dict[str, dict[int, int]] = defaultdict(dict)
    for row in handling:
        if row["type"] == "PICK":
            spans = stops[row["operatorId"]]
            spans[row["assignedTs"]] = max(spans.get(row["assignedTs"], 0), row["endTs"])

    def free(rid: str, at: int) -> bool:
        person = people[rid]
        gaps = [g for g in person["gaps"] if "start" in g]
        if not person["start"] <= at < person["end"] or any(g["start"] <= at < g["end"] for g in gaps):
            return False
        return not any(start <= at <= end for start, end in stops[rid].items())

    walked = 0
    for e, _, _, at in _cell_calls(robot_store_day):
        stand, picker = e["fromLoc"].split("-S")[0] + "-ZP", e["actorId"]
        if standing(picker, at) == stand:
            continue
        walked += 1
        there = [rid for rid in associates if rid != picker and standing(rid, at) == stand and free(rid, at)]
        assert not there, f"{e['id']}: {picker} was called to {stand} with {there} standing free at it"
    assert walked, "the day has associates walking to their robots, so the check compared something"


def test_an_associate_is_called_once_the_robot_stands_at_the_bay(robot_store_day):
    """In a cell nobody is called to a robot still on its way: they would stand at its stand
    while it drove up, with the robots already in their cell waiting."""
    _, _, events, handling = robot_store_day
    called = {row["id"]: row["assignedTs"] for row in handling if row["type"] == "PICK"}
    arrived = {(e["refs"]["taskId"], e["toLoc"]): e["ts"] + e["durMs"] for e in events if e["type"] == "AMR_MOVE"}
    stops = [e for e in events if e["type"] == "AMR_STATE" and e["payload"].get("amrState") == "serve"]
    assert stops
    picks = defaultdict(list)
    for e in _picks(events):
        picks[e["payload"]["robot"]].append(e)
    for stop in stops:
        there = arrived[(stop["refs"]["taskId"], stop["fromLoc"])]
        # A robot makes one stop at a time, so its picks in the stop's span are the stop's.
        mine = [e for e in picks[stop["actorId"]] if stop["ts"] < e["ts"] <= stop["ts"] + stop["durMs"]]
        assert mine, stop["id"]
        for e in mine:
            assert called[e["refs"]["taskId"]] >= there, e["id"]
            assert e["payload"]["pickerWaitMs"] == 0, e["id"]


def test_a_robot_is_on_one_drive_at_a_time(robot_store_day):
    """A robot is on one drive at a time. One sent on from a station it was still driving to,
    when the station's inductor went home, was on two."""
    _, _, events, _ = robot_store_day
    drives = defaultdict(list)
    for e in events:
        if e["type"] == "AMR_MOVE":
            drives[e["actorId"]].append(e)
    assert drives
    for robot, moves in drives.items():
        moves.sort(key=lambda e: e["ts"])
        for before, after in zip(moves, moves[1:]):
            assert after["ts"] >= before["ts"] + before["durMs"], f"{robot}: {after['id']} starts inside {before['id']}"


def test_a_robot_counts_at_a_bay_from_setting_off_for_it_to_its_last_pick_there(robot_store_day):
    """What `_quietest` counts: a robot is at a bay from the moment it sets off for it until its
    last pick there, and at none between."""
    _, _, events, _ = robot_store_day
    assert STOPS, "the fixture day recorded its robots' stops"
    changes = defaultdict(list)
    for robot, bay, at in STOPS:
        changes[robot].append((bay, at))
    drives, picks = defaultdict(list), defaultdict(list)
    for e in events:
        if e["type"] == "AMR_MOVE":
            drives[e["actorId"]].append(e)
        elif e["type"] == "PICK_CONFIRM":
            picks[e["payload"]["robot"]].append(e)
    compared = 0
    for robot, mine in changes.items():
        assert [bay is None for bay, _ in mine] == [False, True] * (len(mine) // 2), f"{robot} counts at one bay at a time"
        before = 0
        for (bay, since), (_, until) in zip(mine[::2], mine[1::2]):
            to_bay = [e for e in drives[robot] if fac_mod.amr_bay(e["toLoc"]) == bay and before <= e["ts"] <= until]
            assert all(e["ts"] >= since for e in to_bay), f"{robot} set off for {bay} before it counted there"
            there = [e for e in picks[robot] if fac_mod.amr_bay(e["fromLoc"]) == bay and since <= e["ts"] <= until]
            later = [e for e in picks[robot] if fac_mod.amr_bay(e["fromLoc"]) == bay and until < e["ts"]]
            nxt = min((e["ts"] for e in drives[robot] if e["ts"] >= until), default=None)
            assert not [e for e in later if nxt is None or e["ts"] < nxt], f"{robot} stopped counting at {bay} with picks to come"
            compared += len(to_bay) + len(there)
            before = until
    assert compared, "the day has drives to bays and picks at them, so the check compared something"
    assert not {robot for robot, mine in changes.items() if mine[-1][0] is not None}, "no robot counts at a bay after the day"


def test_a_robots_pick_looks_again_at_its_stand_and_a_station_or_a_sort_lane_is_looked_at_once(robot_store_day):
    """Only the robots' picks wait for a stand looking at it again (`amr._person`). A station's
    and a sort lane's calls look once, as they did: the cart and shuttle days make those calls
    too, and are to stay as they were."""
    looks = defaultdict(set)
    for role, look_again in CALLS:
        looks[role].add(look_again)
    assert dict(looks) == {"ZONE_PICKER": {True}, "INDUCTOR": {None}, "PALLETIZER": {None}}


def test_a_robot_whose_inductor_went_home_goes_on_only_once_it_is_at_the_station(monkeypatch):
    env = simpy.Environment()
    floor = _Floor(env, None)
    robot = SimpleNamespace(id="BOT-01", at="BAY")
    seen = []

    def drive(ctx, robot, to_loc, hold_ms, refs, mission, claim=None):
        # As `_drive` returns: the robot has set off and is there in 20 seconds.
        return ctx.now + 20_000, ctx.now + 20_000, 0, 0
        yield

    answers = iter([None, (95_000, "IN-02", None)])

    def handover(ctx, **step):
        seen.append(("handover", step["point"], ctx.now))
        return next(answers)
        yield

    def move_on(ctx, robot, refs, mission, hold_ms=0):
        seen.append(("on", robot.id, ctx.now))
        return "ST-2", ctx.now, ctx.now
        yield

    monkeypatch.setattr(amr_flow, "_drive", drive)
    monkeypatch.setattr(amr_flow, "_handover", handover)
    monkeypatch.setattr(amr_flow, "_move_on", move_on)
    out = []

    def dropping():
        out.append((yield from amr_flow._drop_off(
            floor, robot=robot, station="ST-1", claim=None, unload_ms=5_000, cartons=[], refs={}, wave_refs={}, mission={},
        )))

    env.process(dropping())
    env.run()
    # Its first station's inductor has gone home as it sets off: it is sent on when it gets there.
    assert seen == [("handover", "ST-1", 0), ("on", "BOT-01", 20_000), ("handover", "ST-2", 20_000)]
    assert out == [("ST-2", (95_000, "IN-02", None))]


def test_two_associates_of_one_zone_start_the_day_on_stands_of_their_own(robot_store_day):
    _, master, events, _ = robot_store_day
    first: dict[str, str] = {}
    for e in events:
        if e["type"] == "PICK_MOVE" and e["actorId"].startswith("ZP-"):
            first.setdefault(e["actorId"], e["fromLoc"])
    assert len(first) == 10 and len(set(first.values())) == 10
    assert all(master["locations"][loc]["type"] == "AMR_PICK_STAND" for loc in first.values())


def test_a_day_with_more_robots_than_work_passes_the_gate(tmp_path):
    """A day of its own: eight stores on eight trucks, and twelve robots. Each truck's release
    queues missions for its own cartons, and the robot that pulled the truck forward tops up
    from them, so some missions find the board empty. On an order book this small a robot can
    be sent to an induct once, find nothing, park and never be sent again. It books that drive
    as a mission of no cartons (`amr._mission`); with no row at all it worked in the log and
    not in the ledger, and the gate refused a day whose every truck had left complete."""
    cfg = json.loads((STUDIES / "asrs-amr.json").read_text())
    scenario = json.loads((STUDIES / "asrs-amr.robots.json").read_text())
    cfg["world"]["orders"] = 8
    cfg["world"]["demand"].update(routes=2, departures_per_route=4)
    cfg["policy"]["shifts"]["late_crew"] = {
        "zone_pickers": 5, "inductors": 1, "replen_trucks": 1, "palletizers": 1, "shippers": 1, "loaders": 1,
    }
    scenario["policy"]["roster"].update(robots=12, zone_pickers=10, inductors=2, replen_trucks=2)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    (tmp_path / "scenario.json").write_text(json.dumps(scenario))
    try:
        code = gen.main([
            "--quiet", "--seed", "8", "--config", str(tmp_path / "config.json"),
            "--scenario", str(tmp_path / "scenario.json"), "--out", str(tmp_path / "bundle"),
        ])
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())
    assert code == 0, "the generator's invariant gate refused the day"

    def read(name: str):
        with gzip.open(tmp_path / "bundle" / name, "rt") as stream:
            return json.load(stream)

    events, handling = read("events.json.gz"), read("handling.json.gz")
    left = [e for e in events if e["type"] == "TRUCK_DEPART" and e["payload"].get("truckId")]
    assert len(left) == 8 and all(e["payload"]["complete"] for e in left)
    by_id = {e["id"]: e for e in events}
    rows = defaultdict(list)
    for row in handling:
        if row["operatorId"].startswith("BOT-"):
            rows[row["operatorId"]].append(row)
    assert {e["actorId"] for e in events if e["type"] == "AMR_MOVE"} == set(rows), "every robot that drove has its rows"
    for_nothing = [booked[0] for booked in rows.values() if len(booked) == 1 and "lpn" not in booked[0]]
    assert for_nothing, "the day has a robot sent only for work another robot took, so the gate looked at one"
    for row in for_nothing:
        *drives, free = (by_id[event_id] for event_id in row["eventIds"])
        assert drives and all(e["type"] == "AMR_MOVE" and e["actorId"] == row["operatorId"] for e in drives), row["id"]
        assert (free["type"], free["payload"]["amrState"], free["ts"]) == ("AMR_STATE", "idle", row["endTs"]), row["id"]
        assert row["type"] == "MISSION" and row["qty"] == 0 and row["handleMs"] == 0, row["id"]
        assert row["travelMs"] == sum(e["durMs"] for e in drives) > 0, row["id"]
        assert {e["refs"]["taskId"] for e in (*drives, free)} == {row["id"]}, row["id"]


# -- the rules one at a time --------------------------------------------------------------------


def _roster(**heads) -> config_mod.RosterConfig:
    base = config_mod.SimulationConfig().policy.roster
    none = {f.name: 0 for f in dataclasses.fields(base) if isinstance(getattr(base, f.name), int)}
    return dataclasses.replace(base, **{**none, **heads})


def _activate(roster: config_mod.RosterConfig) -> None:
    base = config_mod.SimulationConfig()
    config_mod.set_active(dataclasses.replace(base, policy=dataclasses.replace(base.policy, roster=roster)))


def test_release_by_truck_plans_a_robot_building_per_zone_associate():
    _activate(_roster(robots=6, zone_pickers=10, inductors=2))
    assert release_flow.crew() == ("ZONE_PICKER", 10)
    # A building's own pickers come first, as they did.
    _activate(_roster(cart_pickers=4, robots=6, zone_pickers=10))
    assert release_flow.crew() == ("CART_PICKER", 4)


def test_release_by_truck_refuses_a_roster_with_no_picking_crew():
    for roster in (_roster(replen_trucks=2), _roster(robots=6), _roster(zone_pickers=10)):
        _activate(roster)
        with pytest.raises(config_mod.ConfigError, match="a robot module's zone associates"):
            release_flow.crew()


def test_robots_have_no_place_in_the_shift_plan():
    roster = _roster(robots=6, zone_pickers=10, inductors=2)
    shifts = dataclasses.replace(config_mod.ShiftConfig(), on=True, late_crew={"zone_pickers": 5, "inductors": 1})
    plan = shifts_mod.crew_plan(roster, shifts)
    assert plan["early"] == {"zone_pickers": 5, "inductors": 1} == plan["late"] and plan["night"] == {}
    with pytest.raises(config_mod.ConfigError, match="machines and work no shift"):
        shifts_mod.crew_plan(roster, dataclasses.replace(shifts, late_crew={"robots": 2}))


def _zone_shifts():
    """Two zones and four associates: ZP-01 and ZP-02 early, ZP-03 and ZP-04 late, the odd
    numbers in zone 0 and the even in zone 1. The early shift's first breaks are at 08:00 for
    ZP-01 and 08:15 for ZP-02."""
    ids = [f"ZP-{n:02d}" for n in range(1, 5)]
    master = SimpleNamespace(resources={rid: SimpleNamespace(role="ZONE_PICKER", equipment=None) for rid in ids})
    workers = {rid: SimpleNamespace(id=rid, zone=i % 2, free_at=demand_mod.WINDOW_START) for i, rid in enumerate(ids)}
    cfg = dataclasses.replace(config_mod.ShiftConfig(), on=True, late_crew={"zone_pickers": 2})
    return shifts_mod.Shifts(master, workers, cfg, _roster(zone_pickers=4)), workers


def _clock(hours: float) -> int:
    return demand_mod.WINDOW_START + int((hours - 6) * HOUR_MS)


def test_a_zone_is_its_own_associates_among_those_on_shift():
    shifts, workers = _zone_shifts()
    zone = shifts_mod.LanePost("ZONE_PICKER", 0, None)
    fits = lambda rid, hours: shifts.fits_post(workers[rid], zone, _clock(hours))  # noqa: E731
    # Early shift alone, both shifts, late shift alone.
    assert fits("ZP-01", 7) and not fits("ZP-02", 7)
    assert fits("ZP-01", 10.5) and fits("ZP-03", 10.5) and not fits("ZP-02", 10.5) and not fits("ZP-04", 10.5)
    assert fits("ZP-03", 16) and not fits("ZP-04", 16)


def test_a_zone_with_none_of_its_associates_at_work_is_anyones():
    shifts, workers = _zone_shifts()
    zone = shifts_mod.LanePost("ZONE_PICKER", 0, None)
    # ZP-01 is the only associate of zone 0 on shift at 08:05, and is on a break.
    assert shifts.fits_post(workers["ZP-02"], zone, _clock(8) + 5 * MINUTE_MS)
    assert not shifts.fits_post(workers["ZP-02"], zone, _clock(8) + 16 * MINUTE_MS)
    # A zone no one on shift keeps is anyone's too.
    assert shifts.fits_post(workers["ZP-01"], shifts_mod.LanePost("ZONE_PICKER", 5, None), _clock(7))


def _cell_shifts(**shift_fields):
    """One zone of 22 bays kept by four associates, ZP-01 and ZP-02 early and ZP-04 and ZP-05
    late, and ZP-03 and ZP-06 in the zone next to it. The early shift's first breaks are at
    08:00 for ZP-01, 08:15 for ZP-02 and 08:30 for ZP-03."""
    ids = [f"ZP-{n:02d}" for n in range(1, 7)]
    master = SimpleNamespace(resources={rid: SimpleNamespace(role="ZONE_PICKER", equipment=None) for rid in ids})
    workers = {rid: SimpleNamespace(id=rid, zone=int(i % 3 == 2), free_at=demand_mod.WINDOW_START) for i, rid in enumerate(ids)}
    cfg = dataclasses.replace(config_mod.ShiftConfig(), on=True, late_crew={"zone_pickers": 3}, **shift_fields)
    return shifts_mod.Shifts(master, workers, cfg, _roster(zone_pickers=6)), workers


def _bay(index: int, walk_weight: int = 1) -> shifts_mod.LanePost:
    return shifts_mod.LanePost("ZONE_PICKER", 0, None, place=(index, 22), walk_weight=walk_weight)


def test_a_zones_bays_are_cut_into_cells_of_neighbours_one_to_each_associate():
    cells = lambda people: [shifts_mod.cell_of((i, 22), people)[0] for i in range(22)]  # noqa: E731
    assert cells(1) == [0] * 22
    assert cells(2) == [0] * 11 + [1] * 11
    assert cells(3) == [0] * 8 + [1] * 7 + [2] * 7
    assert cells(4) == [0] * 6 + [1] * 5 + [2] * 6 + [3] * 5
    # More people than bays share the bays round, a bay each.
    assert shifts_mod.cell_of((5, 6), 9) == (5, 6)
    # A zone no one keeps is one cell, and anyone's.
    assert shifts_mod.cell_of((5, 6), 0) == (0, 1)


def test_a_bays_place_runs_along_its_zone_the_two_sides_of_the_walkway_in_turn():
    _activate(_roster(robots=6, zone_pickers=10, inductors=2, palletizers=2))
    fac_mod.use_profile("cart")
    try:
        fac = fac_mod.build_facility()
        places = defaultdict(dict)
        for loc in fac.locations.values():
            if loc.type == "AMR_PICK_STAND":
                places[fac_mod.amr_zone_of(loc)][fac_mod.amr_bay_place(loc)] = loc
            if loc.type == "EACH_PICK":
                # A slot is where its bay is.
                stand = fac.locations[fac_mod.amr_pick_stand_id(fac_mod.amr_bay(loc.id))]
                assert fac_mod.amr_bay_place(loc) == fac_mod.amr_bay_place(stand)
        assert len(places) == fac_mod.amr_zone_count()
        for zone in places.values():
            assert sorted(zone) == [(i, 22) for i in range(22)]
            along = [zone[(i, 22)].pos[2] for i in range(22)]
            # Front to back, the two bays at one place one after the other.
            assert along == sorted(along) and all(along[i] == along[i + 1] for i in range(0, 22, 2))
            assert len({zone[(i, 22)].pos[0] for i in range(0, 22, 2)}) == 1
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())


def test_a_cell_is_its_own_associates_among_those_on_shift():
    shifts, workers = _cell_shifts()
    fits = lambda rid, index, hours: shifts.fits_post(workers[rid], _bay(index), _clock(hours))  # noqa: E731
    # The early shift alone: two cells, the front half of the zone and the back.
    assert fits("ZP-01", 0, 7) and fits("ZP-01", 10, 7) and not fits("ZP-01", 11, 7)
    assert fits("ZP-02", 11, 7) and fits("ZP-02", 21, 7) and not fits("ZP-02", 10, 7)
    # Both shifts: four cells, in id order.
    keeper = lambda index: [rid for rid in workers if fits(rid, index, 10.75)]  # noqa: E731
    assert [keeper(i) for i in (0, 5, 6, 10, 11, 16, 17, 21)] == [
        ["ZP-01"], ["ZP-01"], ["ZP-02"], ["ZP-02"], ["ZP-04"], ["ZP-04"], ["ZP-05"], ["ZP-05"],
    ]
    # The late shift alone. No associate of the next zone ever fits.
    assert fits("ZP-04", 10, 16.5) and fits("ZP-05", 11, 16.5) and not fits("ZP-04", 11, 16.5)
    assert not any(fits(rid, i, hours) for rid in ("ZP-03", "ZP-06") for i in (0, 21) for hours in (7, 10.75, 16.5))
    # Without a place the zone is shared by all its associates on shift, as it was.
    zone = shifts_mod.LanePost("ZONE_PICKER", 0, None)
    assert shifts.fits_post(workers["ZP-01"], zone, _clock(7)) and shifts.fits_post(workers["ZP-02"], zone, _clock(7))


def test_a_cell_whose_associate_is_on_a_break_is_the_zones_others_and_then_anyones():
    shifts, workers = _cell_shifts()
    fits = lambda rid, index, at: shifts.fits_post(workers[rid], _bay(index), at)  # noqa: E731
    # ZP-01 is on a break at 08:05: the zone's other associate picks in both cells, and no one
    # from the next zone comes while they are at work.
    at = _clock(8) + 5 * MINUTE_MS
    assert fits("ZP-02", 0, at) and fits("ZP-02", 21, at) and not fits("ZP-03", 0, at)
    # Back at 08:16, with ZP-02 on theirs.
    at = _clock(8) + 16 * MINUTE_MS
    assert fits("ZP-01", 0, at) and fits("ZP-01", 21, at) and not fits("ZP-02", 0, at)
    # Everyone's break at one time: none of the zone's associates is at work, and it is anyone's.
    shifts, workers = _cell_shifts(stagger_groups=1)
    assert fits("ZP-03", 0, _clock(8) + 5 * MINUTE_MS) and fits("ZP-03", 21, _clock(8) + 5 * MINUTE_MS)
    assert not fits("ZP-03", 0, _clock(8) + 16 * MINUTE_MS)


def test_a_neighbour_may_step_into_the_next_cell_and_no_further():
    shifts, workers = _cell_shifts()
    helps = lambda rid, index, hours: shifts.helps_post(workers[rid], _bay(index), _clock(hours))  # noqa: E731
    # Both shifts: four cells. Only the cells either side of the task's.
    assert [rid for rid in workers if helps(rid, 0, 10.75)] == ["ZP-02"]
    assert [rid for rid in workers if helps(rid, 8, 10.75)] == ["ZP-01", "ZP-04"]
    assert [rid for rid in workers if helps(rid, 21, 10.75)] == ["ZP-04"]
    # One shift: the zone's other associate.
    assert [rid for rid in workers if helps(rid, 0, 7)] == ["ZP-02"]
    assert [rid for rid in workers if helps(rid, 21, 7)] == ["ZP-01"]
    # A zone shared whole has no cells to step between, nor has a group of sort lanes.
    assert not shifts.helps_post(workers["ZP-02"], shifts_mod.LanePost("ZONE_PICKER", 0, None), _clock(7))
    assert not shifts.helps_post(workers["ZP-02"], shifts_mod.LanePost("ZONE_PICKER", 0, lambda lane, people: 0), _clock(7))
    # Nobody leaves their zone for the one alongside, break or no break.
    assert not any(helps(rid, i, hours) for rid in ("ZP-03", "ZP-06") for i in (0, 21) for hours in (7, 8.1, 10.75))


def _cell_pool(env: simpy.Environment):
    """The pool of `_cell_shifts`' six associates on a clock, everyone standing free at stand 0
    of a row of stands a metre apart, each named by its number."""
    shifts, _ = _cell_shifts()
    workers = {
        rid: sim_mod.Worker(id=rid, role="ZONE_PICKER", equipment=None, max_level=0, at="0", free_at=0, zone=p.worker.zone)
        for rid, p in shifts.people.items()
    }
    for rid, p in shifts.people.items():
        p.worker = workers[rid]
    row = SimpleNamespace(route_length=lambda a, b: float(abs(int(a) - int(b))), node_of=lambda loc: (0.0, float(loc)))
    pool = sim_mod.Pool(workers, graph=row)
    pool.shifts = shifts
    pool.disruptions.shifts = shifts
    for w in workers.values():
        pool.idle(env, w)
    return pool, workers


def test_a_robot_in_a_cell_is_its_associates_and_the_neighbours_only_while_they_are_busy():
    env = simpy.Environment(initial_time=_clock(7))
    pool, workers = _cell_pool(env)
    # The early shift alone: ZP-01 keeps the front cell and ZP-02 the back.
    first = pool.request(env, "ZONE_PICKER", "0", zone=_bay(0))
    assert first.bound.value is workers["ZP-01"]
    # A second robot in the front cell while ZP-01 is busy: the neighbour standing free comes.
    second = pool.request(env, "ZONE_PICKER", "4", zone=_bay(4))
    assert second.bound.value is workers["ZP-02"]
    # A third waits: no one of this zone is free, and the next zone's associate never comes.
    third = pool.request(env, "ZONE_PICKER", "6", zone=_bay(6))
    assert not third.bound.triggered and pool.is_idle(workers["ZP-03"])
    # ZP-02 frees first, with a robot now waiting in their own cell too: their own first.
    own = pool.request(env, "ZONE_PICKER", "20", zone=_bay(20))
    assert pool.idle(env, workers["ZP-02"]) is own
    # Free again with nothing of their own waiting, they step into the front cell.
    assert pool.idle(env, workers["ZP-02"]) is third


def test_an_associate_standing_free_at_the_bay_picks_for_the_robot_that_comes_to_it():
    env = simpy.Environment(initial_time=_clock(7))
    pool, workers = _cell_pool(env)
    # ZP-02 keeps the back cell and has just helped at bay 4, in ZP-01's: they stand there free.
    workers["ZP-02"].at = "4"
    again = pool.request(env, "ZONE_PICKER", "4", zone=_bay(4))
    assert again.bound.value is workers["ZP-02"], "ZP-01, called from stand 0, would wait for that stand to clear"
    # The next robot, at another bay of the front cell, is the cell's own associate's.
    assert pool.request(env, "ZONE_PICKER", "5", zone=_bay(5)).bound.value is workers["ZP-01"]
    # Someone on a break at the bay has left the floor: the cell's own associate is called.
    env = simpy.Environment(initial_time=_clock(8) + 20 * MINUTE_MS)
    pool, workers = _cell_pool(env)
    workers["ZP-02"].at = "4"
    assert pool.request(env, "ZONE_PICKER", "4", zone=_bay(4)).bound.value is workers["ZP-01"]
    # A zone its people share whole is theirs alone, whoever stands at the bay.
    env = simpy.Environment(initial_time=_clock(7))
    pool, workers = _cell_pool(env)
    workers["ZP-03"].at = "4"
    whole = shifts_mod.LanePost("ZONE_PICKER", 0, None)
    assert pool.request(env, "ZONE_PICKER", "4", zone=whole).bound.value is not workers["ZP-03"]


def test_a_neighbour_back_from_a_break_steps_in_for_a_robot_waiting_in_the_next_cell():
    env = simpy.Environment(initial_time=_clock(8) + 20 * MINUTE_MS)
    pool, workers = _cell_pool(env)
    # ZP-01 has a robot in hand and ZP-02, of the back cell, is on their break.
    pool.leave_idle(workers["ZP-01"])
    waiting = pool.request(env, "ZONE_PICKER", "3", zone=_bay(3))
    assert not waiting.bound.triggered
    back = pool.shifts.available_from("ZP-02", int(env.now))
    env.run(until=back + 1)
    assert waiting.bound.value is workers["ZP-02"], "back at work beside a robot they may pick for"


def test_posts_shared_out_again_go_to_their_own_associates_before_a_neighbour():
    env = simpy.Environment(initial_time=_clock(7))
    pool, workers = _cell_pool(env)
    for rid in ("ZP-01", "ZP-02"):
        pool.leave_idle(workers[rid])
    front = pool.request(env, "ZONE_PICKER", "3", zone=_bay(3))
    # Both free as the posts are shared out again, the back cell's associate first in the list.
    pool._idle.extend([workers["ZP-02"], workers["ZP-01"]])
    pool.reoffer_all(env)
    assert front.bound.value is workers["ZP-01"] and pool.is_idle(workers["ZP-02"])
    # With the front cell's associate busy, the neighbour is offered what waits there.
    second = pool.request(env, "ZONE_PICKER", "4", zone=_bay(4))
    assert second.bound.value is workers["ZP-02"]
    third = pool.request(env, "ZONE_PICKER", "5", zone=_bay(5))
    assert not third.bound.triggered
    pool._idle.append(workers["ZP-02"])
    pool.reoffer_all(env)
    assert third.bound.value is workers["ZP-02"]


def test_an_associate_takes_the_nearest_robot_waiting_unless_one_has_waited_much_longer():
    weight = amr_flow.CELL_WALK_WEIGHT
    assert weight > 1

    def taken(gap_ms: int, walk_weight: int) -> str:
        """Which of two robots ZP-01, busy at stand 0, takes when free: one that came first to
        stand 10, or one that came ``gap_ms`` later to stand 1."""
        env = simpy.Environment(initial_time=_clock(7))
        pool, workers = _cell_pool(env)
        for rid in ("ZP-01", "ZP-02"):
            pool.leave_idle(workers[rid])
        far = pool.request(env, "ZONE_PICKER", "10", zone=_bay(10, walk_weight))
        env.run(until=env.now + gap_ms)
        near = pool.request(env, "ZONE_PICKER", "1", zone=_bay(1, walk_weight))
        return {far: "far", near: "near"}[pool.idle(env, workers["ZP-01"])]

    # Nine metres further to walk: that many seconds at this speed, counted `weight` times.
    walk_ms = 9 / sim_mod.speed_of(None) * 1000
    assert taken(int(walk_ms * weight) - 1000, weight) == "near"
    assert taken(int(walk_ms * weight) + 1000, weight) == "far", "it has waited that much longer"
    # Unweighted, as every other post is, the one waiting longer goes first but for the walk.
    assert taken(int(walk_ms) + 1000, 1) == "far" and taken(int(walk_ms) - 1000, 1) == "near"
    assert shifts_mod.LanePost("ZONE_PICKER", 0, None).walk_weight == 1


class _Module:
    """As much of a day as a robot ranking its bays needs: the clock, the shifts, where each bay
    is (22 in pick aisle 0, B00 on, and 22 in pick aisle 1, C00 on), and the bay each other
    robot is at."""

    def __init__(self, shifts, at: int, stops: dict[str, str]) -> None:
        self.shifts, self.now = shifts, at
        self._amr_places = {f"{'BC'[zone]}{i:02d}": (zone, zone, (i, 22)) for zone in (0, 1) for i in range(22)}
        self._amr_stops = dict(stops)


def test_a_robot_goes_first_to_the_cell_with_the_fewest_robots_waiting():
    shifts, _ = _cell_shifts()
    # Two robots in the aisle's front cell and one in its back cell.
    floor = _Module(shifts, _clock(7), {"BOT-01": "B00", "BOT-02": "B04", "BOT-03": "B20"})
    assert amr_flow._quietest(floor, ["B02", "B09", "B12", "B15"]) == ["B12", "B15", "B02", "B09"]
    # Equal counts leave the order as it came, which is the pick loop's.
    floor = _Module(shifts, _clock(7), {"BOT-01": "B00", "BOT-03": "B20"})
    assert amr_flow._quietest(floor, ["B15", "B02", "B12", "B09"]) == ["B15", "B02", "B12", "B09"]
    # With both shifts on the cells are half as long: four robots, in three of the four cells.
    floor = _Module(shifts, _clock(10.75), {"BOT-01": "B00", "BOT-02": "B04", "BOT-03": "B20", "BOT-04": "B12"})
    assert amr_flow._quietest(floor, ["B02", "B09", "B12", "B18"]) == ["B09", "B12", "B18", "B02"]


def test_a_cell_whose_associate_is_on_a_break_counts_every_robot_in_its_zone():
    shifts, _ = _cell_shifts()
    # ZP-01 is on a break at 08:05, and ZP-02 has their own cell's two robots to pick first.
    at = _clock(8) + 5 * MINUTE_MS
    floor = _Module(shifts, at, {"BOT-01": "B12", "BOT-02": "B20"})
    assert amr_flow._quietest(floor, ["B02", "B15"]) == ["B02", "B15"], "two robots wait for ZP-02 either way"
    floor = _Module(shifts, at, {"BOT-01": "B12", "BOT-02": "B20", "BOT-03": "B03"})
    assert amr_flow._quietest(floor, ["B02", "B15"]) == ["B15", "B02"], "a third waits in the cell left"


def test_a_robot_leaves_its_aisle_only_for_a_cell_with_more_than_two_fewer_robots_waiting():
    shifts, _ = _cell_shifts()
    assert amr_flow.AISLE_CHANGE_ROBOTS == 2
    # The next aisle has one associate on shift at 07:00, so it is one cell.
    one, two = {"BOT-01": "B00"}, {"BOT-01": "B00", "BOT-02": "B04"}
    # One robot waits ahead in its own cell and none in the next aisle: it stays.
    assert amr_flow._quietest(_Module(shifts, _clock(7), one), ["C05", "B02"], here="B09") == ["B02", "C05"]
    # Two wait ahead: the two bays count the same, and the one in its own aisle comes first.
    assert amr_flow._quietest(_Module(shifts, _clock(7), two), ["B02", "C05"], here="B09") == ["B02", "C05"]
    # Three wait ahead, more than two fewer in the next aisle: the drive round is worth it.
    three = {**two, "BOT-03": "B08"}
    assert amr_flow._quietest(_Module(shifts, _clock(7), three), ["B02", "C05"], here="B09") == ["C05", "B02"]
    # From a station no aisle is its own, and the fewest waiting decides alone.
    assert amr_flow._quietest(_Module(shifts, _clock(7), one), ["B02", "C05"]) == ["C05", "B02"]


@contextlib.contextmanager
def _cells_on():
    """A day of shifts with ``policy.amr.cells`` set, for as long as a test needs it."""
    base = config_mod.SimulationConfig()
    policy = dataclasses.replace(
        base.policy, amr=dataclasses.replace(base.policy.amr, cells=True),
        shifts=dataclasses.replace(base.policy.shifts, on=True),
    )
    config_mod.set_active(dataclasses.replace(base, policy=policy))
    try:
        yield
    finally:
        config_mod.set_active(config_mod.SimulationConfig())


class _CellFloor(_Module):
    """`_Module` with the robots' stopping points and where the station and each bay named
    stand, for a robot choosing its next bay: a station at the front of aisle B, its bays a
    metre apart."""

    def __init__(self, shifts, at: int, stops: dict[str, str]) -> None:
        super().__init__(shifts, at, stops)
        self.env = simpy.Environment(initial_time=at)
        self.charge_bays: dict[str, str] = {}
        spots = {"ST": (0.0, 0.0, -5.0), **{f"B{i:02d}": (0.0, 0.0, float(i)) for i in range(22)}}
        self.fac = SimpleNamespace(locations={loc: SimpleNamespace(pos=pos) for loc, pos in spots.items()})


def _next(floor: _CellFloor, at: str, points: list[str], left: list[int], here: int | None) -> str:
    """The bay a robot standing at ``at`` goes to next (`amr._next_bay`)."""
    out = []

    def choosing():
        k, _ = yield from amr_flow._next_bay(floor, SimpleNamespace(id="BOT-01", at=at), points, left, here, {}, {})
        out.append(points[k])

    floor.env.process(choosing())
    floor.env.run()
    return out[0]


def test_a_robot_choosing_its_next_bay_takes_the_one_in_the_quietest_cell_where_cells_are_on():
    shifts, _ = _cell_shifts()
    # Two robots wait in aisle B's front cell, bays 0 to 10 at 07:00, and none in its back cell.
    waiting = {"BOT-02": "B00", "BOT-03": "B04"}

    def floor() -> _CellFloor:
        return _CellFloor(shifts, _clock(7), waiting)

    # Cells off: the next free bay along the loop, and from a station the nearest.
    assert _next(floor(), "B01", ["B01", "B02", "B12"], [1, 2], 0) == "B02"
    assert _next(floor(), "ST", ["B02", "B12"], [0, 1], None) == "B02"
    with _cells_on():
        assert _next(floor(), "B01", ["B01", "B02", "B12"], [1, 2], 0) == "B12"
        assert _next(floor(), "ST", ["B02", "B12"], [0, 1], None) == "B12"
        # From a bay the aisle it stands in counts: two fewer in the next aisle is not enough.
        assert _next(floor(), "B09", ["B02", "B09", "C05"], [0, 2], 1) == "B02"
    assert _next(floor(), "B09", ["B02", "B09", "C05"], [0, 2], 1) == "C05", "cells off: on round the loop"


def test_a_pick_in_a_cell_carries_its_place_and_the_weight_of_the_walk():
    shifts, workers = _cell_shifts()
    floor = _Module(shifts, _clock(7), {})
    floor.pool = SimpleNamespace(of_role=lambda role: list(workers.values()))
    assert amr_flow._post_of(floor, "ZONE_PICKER", "B03-S01") == shifts_mod.LanePost("ZONE_PICKER", 0, None)
    with _cells_on():
        post = amr_flow._post_of(floor, "ZONE_PICKER", "B03-S01")
    assert post == shifts_mod.LanePost("ZONE_PICKER", 0, None, (3, 22), amr_flow.CELL_WALK_WEIGHT)


def test_a_fleet_larger_than_the_charger_banks_parks_either_side_of_the_station_exits():
    cfg = _study("asrs-amr.json", "asrs-amr.robots.json")
    robots = cfg.policy.roster.robots
    config_mod.set_active(cfg)
    fac_mod.use_profile(cfg.world.profile)
    try:
        banks, homes = fac_mod.amr_home_points(28), fac_mod.amr_home_points(robots)
        with pytest.raises(fac_mod.LayoutError, match="the apron's chargers hold 133 robots, not 134"):
            fac_mod.amr_home_points(134)
        exits = sorted({fac_mod.amr_station_exit_x(x) for x in fac_mod.amr_station_xs()})
        corridor_row = fac_mod.STORAGE["z"][0] + fac_mod.AMR_APRON_DZ["bank"][1]
        built = fac_mod.build_facility()
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())
    assert robots > 28, "the store day's fleet is larger than the two banks"
    assert homes[:28] == banks and len(set(homes)) == robots
    bank_columns = {x for x, _ in banks}
    for x, z in homes[28:]:
        assert z == pytest.approx(corridor_row), "the first of them stand clear of the stations' row"
        assert any(abs(abs(x - lane) - fac_mod.AMR_HOME_DX) < 1e-9 for lane in exits), "either side of a station's way out"
        assert all(abs(x - b) >= 2 * fac_mod.AMR_HOME_DX for b in bank_columns), "clear of an end bank's chargers"
    # The study's own roster is built, a charger to each robot.
    assert [(loc.pos[0], loc.pos[2]) for loc in (built.locations[fac_mod.amr_home_id(i)] for i in range(robots))] == homes
    assert fac_mod.amr_home_id(robots) not in built.locations


def test_cells_need_zones_and_a_day_of_shifts():
    with pytest.raises(config_mod.ConfigError, match="policy.amr.zones"):
        config_mod.AmrConfig(cells=True, zones=False)
    policy = config_mod.SimulationConfig().policy
    with pytest.raises(config_mod.ConfigError, match="policy.shifts.on"):
        dataclasses.replace(policy, amr=dataclasses.replace(policy.amr, cells=True))
    on = dataclasses.replace(policy.shifts, on=True)
    assert dataclasses.replace(policy, shifts=on, amr=dataclasses.replace(policy.amr, cells=True)).amr.cells
    assert _study("asrs-amr.json", "asrs-amr.robots.json").policy.amr.cells, "the store day's robots work in cells"


def test_a_person_on_a_break_or_off_shift_is_away_unless_they_have_work_in_hand():
    shifts, workers = _zone_shifts()
    assert not shifts.away("ZP-01", _clock(7))
    assert shifts.away("ZP-03", _clock(7)), "the late shift is not in yet"
    assert shifts.away("ZP-01", _clock(8) + 5 * MINUTE_MS), "on a break"
    assert shifts.away("ZP-01", _clock(15)), "gone home"
    assert not shifts.away("ZP-03", _clock(18.5)), "the last shift works on"
    assert not shifts.away("BOT-01", _clock(7)), "no one the shift plan knows"
    # A break that falls due while its person is at work waits, and they are not away.
    shifts.take("ZP-02")
    assert not shifts.away("ZP-02", _clock(8) + 20 * MINUTE_MS)
    shifts.done("ZP-02")
    assert shifts.away("ZP-02", _clock(8) + 20 * MINUTE_MS)


def test_the_people_at_a_post_leave_the_floor_when_they_are_not_at_work_in_every_building():
    def worker(role: str, equipment: str | None = None) -> sim_mod.Worker:
        return sim_mod.Worker(id="W", role=role, equipment=equipment, max_level=0, at="X", free_at=0)

    _activate(_roster(robots=6, zone_pickers=10, inductors=2, palletizers=2))
    assert all(sim_mod.leaves_floor(worker(role)) for role in ("ZONE_PICKER", "INDUCTOR", "PALLETIZER"))
    assert not sim_mod.leaves_floor(worker("ROBOT", "AMR"))
    assert not sim_mod.leaves_floor(worker("REPLEN", "REACH_TRUCK"))
    # A cart or a shuttle building's palletizer too: one who has gone home holds no lane end.
    _activate(_roster(cart_pickers=4, palletizers=2))
    assert sim_mod.leaves_floor(worker("PALLETIZER"))
    assert not sim_mod.leaves_floor(worker("SHIPPER", "PALLET_JACK"))


def test_ground_a_person_stepped_off_is_free_to_stand_on():
    person = traffic.Footprint(0.6, 0.6)
    a, b = (0.0, 0.0), (10.0, 0.0)
    adjacency = {a: [(b, math.dist(a, b))], b: [(a, math.dist(a, b))]}
    floor = traffic.Traffic(adjacency, 0.0)
    floor.stand("away", b, 0.0, person, 0)
    assert floor.standing("away") and floor.standing_on("caller", person, [a, b]) == ["away"]
    floor.step_off("away", 1_000)
    assert not floor.standing("away") and floor.standing_on("caller", person, [a, b]) == []
    points, times = floor.drive("caller", person, a, b, 1_000, 1.0, lambda nodes: list(nodes))
    assert points[-1] == b and times[-1] == 11_000, "no wait for someone who is not there"


class _Floor:
    """As much of a day as a call for a person needs: a clock, a pool and stands that are free."""

    def __init__(self, env: simpy.Environment, pool: sim_mod.Pool) -> None:
        self.env, self.pool, self.shifts = env, pool, None

    @property
    def now(self) -> int:
        return int(self.env.now)

    def face_peek(self, stand: str, at: int) -> int:
        return at

    def kit(self, person, role):
        return
        yield


def test_a_call_looks_again_at_a_stand_held_by_someone_waiting_to_leave_it():
    env = simpy.Environment(initial_time=1_000)
    inductor = sim_mod.Worker(id="IN-01", role="INDUCTOR", equipment=None, max_level=0, at="STAND", free_at=0, zone=0)
    here = SimpleNamespace(route_length=lambda a, b: 0.0, node_of=lambda loc: (0.0, 0.0))
    pool = sim_mod.Pool({inductor.id: inductor}, graph=here)
    pool.idle(env, inductor)
    floor = _Floor(env, pool)
    # Someone blocked on their way off the stand holds it FACE_HOLD_MS past each look
    # (`SimContext._hold_face`), and leaves 40 seconds on.
    left = 1_000 + 40_000
    floor.face_peek = lambda stand, at: at if at >= left else at + sim_mod.FACE_HOLD_MS
    answers = []

    def robot_waits(**how):
        answers.append((yield from amr_flow._person(floor, "INDUCTOR", "STAND", zone=0, **how)))

    env.process(robot_waits(look_again=True))
    env.run()
    (person, called, walk, walk_ms, there), = answers
    assert person is inductor and walk is None and walk_ms == 0
    assert left <= called == there <= left + sim_mod.GO_RECHECK_MS, "called at the first look after the stand was left"
    # Looked at once, as a station's and a sort lane's calls are: asked when the hold runs out.
    env = simpy.Environment(initial_time=1_000)
    pool = sim_mod.Pool({inductor.id: inductor}, graph=here)
    pool.idle(env, inductor)
    floor = _Floor(env, pool)
    floor.face_peek = lambda stand, at: at if at >= left else at + sim_mod.FACE_HOLD_MS
    env.process(robot_waits())
    env.run()
    assert answers[-1][1] == 1_000 + sim_mod.FACE_HOLD_MS


def test_a_call_for_an_inductor_who_goes_home_first_is_taken_back():
    env = simpy.Environment(initial_time=1_000)
    # The station's inductor is busy elsewhere until they go home, so they never take the call.
    inductor = sim_mod.Worker(id="IN-01", role="INDUCTOR", equipment=None, max_level=0, at="X", free_at=0, zone=0)
    pool = sim_mod.Pool({inductor.id: inductor}, graph=None)
    floor = _Floor(env, pool)
    answers = []

    def robot_waits(until):
        answers.append(((yield from amr_flow._person(floor, "INDUCTOR", "STAND", zone=0, until=until)), floor.now))

    env.process(robot_waits(5_000))
    env.run()
    assert answers == [(None, 5_000)], "the robot is told at the moment the inductor leaves"
    assert pool._queue == [], "and its call is no longer waiting for anyone"
    # Already gone: no call is made at all.
    env.process(robot_waits(4_000))
    env.run()
    assert answers[-1] == (None, 5_000) and pool._queue == []


def test_a_day_that_can_no_longer_close_stops_and_names_what_waits():
    env = simpy.Environment()

    def stranded():
        yield env.event()  # someone who never comes

    def finishes():
        yield env.timeout(10)

    def dispatcher(tasks):
        while True:
            sim_mod.check_can_close(env, tasks)
            yield env.timeout(60_000)

    tasks = [env.process(stranded()), env.process(finishes())]
    env.process(dispatcher(tasks))
    with pytest.raises(RuntimeError, match=r"the day cannot close: nothing more is scheduled and 1 task\(s\) still wait \(stranded\)"):
        env.run()
    assert env.now == 60_000, "at the first poll with nothing else scheduled"

    # While anything is still scheduled the day goes on.
    env = simpy.Environment()
    env.process(finishes())
    sim_mod.check_can_close(env, [])


# -- the study's files --------------------------------------------------------------------------


def _arms():
    return (
        _study("asrs-before.json", "asrs-before.carts.json"),
        _study("asrs.json", "asrs.shuttle.json"),
        _study("asrs-amr.json", "asrs-amr.robots.json"),
    )


def test_the_robot_arm_faces_the_store_day_of_the_cart_and_shuttle_arms():
    cart, shuttle, robots = _arms()
    for field in ("orders", "skus", "inbound_asns", "seed", "demand", "families"):
        assert getattr(robots.world, field) == getattr(cart.world, field) == getattr(shuttle.world, field), field
    # The robots pick in the cart building, whose module has room for the whole item range.
    assert robots.world.profile == cart.world.profile == "cart"
    assert robots.world.site != cart.world.site
    for field in ("waves", "restock", "standards", "physics", "dispatch", "pallet"):
        ours, theirs = getattr(robots.policy, field), getattr(cart.policy, field)
        if field == "waves":
            # The standard rate is each building's own, per head of its own picking crew.
            ours, theirs = (dataclasses.replace(w, standard_lines_per_hour=1.0) for w in (ours, theirs))
        assert ours == theirs, field
    hours = lambda cfg: dataclasses.replace(cfg.policy.shifts, late_crew={}, night_crew={})  # noqa: E731
    assert hours(robots) == hours(cart) == hours(shuttle)
    assert robots.policy.roster.cart_pickers == 0 and robots.policy.roster.robots > 0


def test_the_three_arms_read_every_time_from_one_standards_file():
    cart, shuttle, robots = _arms()
    assert robots.standards_file.name == cart.standards_file.name == shuttle.standards_file.name == "store-day"
    assert robots.standards_file.digest == cart.standards_file.digest == shuttle.standards_file.digest
    # The study config sets no time of its own, so a site's file changes all three buildings alike.
    assert "times" not in json.loads((STUDIES / "asrs-amr.json").read_text())["policy"]
    assert robots.policy.times == cart.policy.times
    assert robots.policy.standards == cart.policy.standards


def test_the_robot_arms_support_crew_is_the_cart_arms():
    cart, _, robots = _arms()
    support = ("replen_trucks", "palletizers", "putaway_trucks", "receivers", "shippers", "loaders")
    for field in support:
        assert getattr(robots.policy.roster, field) == getattr(cart.policy.roster, field), field
        assert robots.policy.shifts.late_crew.get(field, 0) == cart.policy.shifts.late_crew.get(field, 0), field
