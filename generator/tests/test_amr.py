"""Collaborative robot picking in a robot pick module, against a small robot day.

The robot checks in the invariant gate are each run against a bundle broken on purpose, so a
green result means the check looked and found nothing, not that it could not have found it.
"""

import contextlib
import copy
import dataclasses
from collections import defaultdict
from types import SimpleNamespace

import numpy as np
import pytest
import simpy

import config as config_mod
import demand as demand_mod
import facility as fac_mod
import generate as gen
import validate as validate_mod
import flows.equipment as equipment_flow
from events import AMR_LEDGER_TASK_TYPES, LEDGER_TASK_TYPES, EventLog
from flows import amr as amr_flow
from flows.amr import pick_sequence
from routing import Stop
from sim import SimContext, build_pool, default_start_positions


def _robot_config() -> config_mod.SimulationConfig:
    base = config_mod.SimulationConfig()
    world = dataclasses.replace(base.world, profile="amr")
    roster = dataclasses.replace(
        base.policy.roster, order_pickers=0, robots=8, zone_pickers=9, inductors=4, packers=0, palletizers=2,
    )
    amr = dataclasses.replace(base.policy.amr, top="array")
    # The study's own policies (studies/amr-zone.robots.json), so the small day runs what ships.
    policy = dataclasses.replace(
        base.policy, roster=roster, amr=amr, slotting="zone_balanced", replenish_to="capacity",
    )
    return dataclasses.replace(base, world=world, policy=policy)


@contextlib.contextmanager
def _robot_building():
    """The robot module building and a robot roster, for as long as a test needs them."""
    config_mod.set_active(_robot_config())
    fac_mod.use_profile("amr")
    try:
        yield
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())


@pytest.fixture(scope="session")
def robot_run():
    """One small robot day in the robot module building, built once and shared."""
    with _robot_building():
        rng = np.random.default_rng(11)
        fac = fac_mod.build_facility()
        master = demand_mod.build_master(rng, fac, sku_count=1800, order_count=80, asn_count=2)
        log = EventLog()
        bays = equipment_flow.assign_bays(fac, master)
        pool = build_pool(master, fac, default_start_positions(master, fac, bays), demand_mod.WINDOW_START)
        ctx = SimContext(fac=fac, master=master, log=log, rng=rng, pool=pool, inv=dict(master.inventory))
        ctx.charge_bays = bays
        gen.run_simulation(ctx, routing="serpentine", say=lambda *a, **k: None)
        return ctx, log.sorted_events(), log.sorted_handling()


def _robot_picks(events):
    return [e for e in events if e["type"] == "PICK_CONFIRM" and (e.get("payload") or {}).get("robot")]


def test_robots_carry_the_each_pick_lane(robot_run):
    _, events, _ = robot_run
    picks = [e for e in events if e["type"] == "PICK_CONFIRM" and (e.get("payload") or {}).get("pickType") == "EACH"]
    assert picks, "the day has each-pick lines"
    assert all((e["payload"] or {}).get("robot") for e in picks), "every each pick goes into a robot"
    assert not any(e["actorId"].startswith("PK-") for e in picks), "no order picker remains on a robot day"


def test_every_pick_into_a_robot_says_both_waits(robot_run):
    _, events, _ = robot_run
    for e in _robot_picks(events):
        assert e["payload"]["robotWaitMs"] >= 0 and e["payload"]["pickerWaitMs"] >= 0


def test_the_ledger_books_missions_inducts_and_drop_offs(robot_run):
    _, events, handling = robot_run
    types = {row["type"] for row in handling}
    assert set(AMR_LEDGER_TASK_TYPES) <= types
    missions = [row for row in handling if row["type"] == "MISSION"]
    assert all(row["operatorId"].startswith("BOT") for row in missions)
    working = {e["actorId"] for e in events if e.get("actorId") and not e["actorId"].startswith(("TOTE", "CTN", "PLT", "TRL", "CS"))}
    assert working - {row["operatorId"] for row in handling} == set()


def test_a_zone_associate_picks_only_in_their_own_zone(robot_run):
    ctx, events, _ = robot_run
    picks = _robot_picks(events)
    assert picks
    zones = set()
    with _robot_building():
        for e in picks:
            zone = fac_mod.amr_zone_of(ctx.fac.locations[e["fromLoc"]])
            assert ctx.pool.worker(e["actorId"]).zone == zone, e["id"]
            zones.add(zone)
    assert len(zones) > 1, "the day reaches more than one zone, so the check compared something"


def test_a_robot_stops_once_at_each_bay_and_never_waits_at_one_for_a_bay_behind_it(robot_run):
    """A robot takes its bays in the pick loop's order, but passes over one another robot holds
    for one of its own that is free. Read from the day: no bay is visited twice, and a step back
    in the loop's order is only ever taken at once, the bay being free that instant. A robot
    left waiting at a bay for one behind it is how two robots block each other for good. This
    small day has no robot with none of its bays free, so where a robot waits is tested rule by
    rule below."""
    ctx, events, _ = robot_run
    missions: dict[str, list[dict]] = {}
    for e in events:
        if e["type"] in ("AMR_MOVE", "AMR_STATE") and e["refs"].get("taskId"):
            missions.setdefault(e["refs"]["taskId"], []).append(e)
    back = on = 0
    with _robot_building():
        for steps in missions.values():
            stops = [e["toLoc"] for e in steps if e["type"] == "AMR_MOVE" and validate_mod._bay(e["toLoc"]) != e["toLoc"]]
            assert len(set(stops)) == len(stops), "a bay is one stop of a mission"
            loop = [s.loc_id for s in pick_sequence(ctx, [Stop(loc_id=loc, aisle=None, z=0.0) for loc in stops])]
            picked = None
            for e in steps:
                if e["type"] == "AMR_STATE" and e["payload"].get("amrState") == "serve":
                    picked = (loop.index(e["fromLoc"]), e["ts"] + e["durMs"])
                elif e["type"] == "AMR_MOVE" and picked is not None:
                    at, since = picked
                    picked = None
                    if e["toLoc"] not in loop:
                        continue  # home to wait, or a station: it holds no bay there
                    if loop.index(e["toLoc"]) > at:
                        on += 1
                        continue
                    back += 1
                    # At once, give or take the bay's booking: the gap a stand point keeps
                    # between two units, after the last pick and after the unit that left.
                    assert e["ts"] - since <= 3_000, f"{e['actorId']} waited at a bay for {e['toLoc']}, behind it"
    assert back and on, "the day has robots going on round the loop and robots stepping back, so the check compared both"


class _Bays:
    """As much of a day as a robot choosing its next bay needs: a clock, the stopping points,
    and where each bay is."""

    def __init__(self) -> None:
        self.env = simpy.Environment()
        self.charge_bays = {"BOT-01": "HOME"}
        self.fac = SimpleNamespace(locations={})
        self.held: list[tuple[str, str]] = []

    @property
    def now(self) -> int:
        return int(self.env.now)

    def hold_point(self, loc_id: str, owner: str) -> None:
        self.held.append((loc_id, owner))

    def take(self, bay: str):
        """Another robot takes the bay; returns its claim."""
        points, _ = amr_flow._points(self)
        return points.setdefault(bay, simpy.Resource(self.env, capacity=1)).request()

    def free(self, bay: str, claim, at: int) -> None:
        self.env.timeout(at).callbacks.append(lambda _: amr_flow._points(self)[0][bay].release(claim))


def _choose(floor: _Bays, robot, left: list[int], here: int | None, bays=("B0", "B1", "B2", "B3")):
    """Run the robot's choice of its next bay to its end; returns (index of the bay, when)."""
    out = []

    def choosing():
        k, _ = yield from amr_flow._next_bay(floor, robot, list(bays), left, here, {}, {})
        out.append((k, floor.now))

    floor.env.process(choosing())
    floor.env.run()
    return out[0]


def _robot(at: str = "B1"):
    return SimpleNamespace(id="BOT-01", at=at)


def test_a_robot_goes_to_its_next_free_bay_along_the_loop():
    floor = _Bays()
    assert _choose(floor, _robot(), left=[0, 2, 3], here=1) == (2, 0)


def test_a_robot_passes_over_a_taken_bay_for_one_that_is_free():
    floor = _Bays()
    floor.take("B2")
    # The next along the loop is taken: on to the one after it.
    assert _choose(floor, _robot(), left=[0, 2, 3], here=1) == (3, 0)
    # Every bay further along is taken now: the one behind it is free this instant.
    assert _choose(floor, _robot(), left=[0, 2], here=1) == (0, 0)
    assert floor.held == [], "it never went home to wait"


def test_a_robot_with_no_bay_free_waits_where_it_stands_only_for_a_bay_further_along():
    floor = _Bays()
    behind, ahead = floor.take("B0"), floor.take("B2")
    # The bay behind it frees first. It is not waiting for that one: holding its own bay, it
    # would close a ring with the robots that wait for the bay it holds.
    floor.free("B0", behind, 10_000)
    floor.free("B2", ahead, 60_000)
    assert _choose(floor, _robot(), left=[0, 2], here=1) == (2, 60_000)
    assert floor.held == [], "it waited at its bay, not at home"


def test_a_robot_with_only_bays_behind_it_taken_waits_for_one_at_home(monkeypatch):
    floor = _Bays()
    robot = _robot("B3")
    drives = []

    def drive(ctx, robot, to_loc, hold_ms, refs, mission, claim=None):
        drives.append((robot.at, to_loc))
        robot.at = to_loc
        return ctx.now, ctx.now, 0, 0
        yield

    monkeypatch.setattr(amr_flow, "_drive", drive)
    behind = floor.take("B0")
    floor.free("B0", behind, 30_000)
    assert _choose(floor, robot, left=[0], here=3) == (0, 30_000)
    assert drives == [("B3", "HOME")] and floor.held == [("HOME", "BOT-01")], "it left its bay and waited on its charger"


def test_claiming_a_free_bay_never_waits_and_leaves_no_claim_behind():
    floor = _Bays()
    floor.take("B0")
    points, _ = amr_flow._points(floor)
    assert amr_flow._claim_free(floor, ["B0"]) is None
    assert not points["B0"].queue, "it does not queue for a bay it passes over"
    bay, claim = amr_flow._claim_free(floor, ["B0", "B1", "B2"])
    assert bay == "B1" and claim.triggered and points["B1"].count == 1
    assert amr_flow._claim_free(floor, ["B0", "B1"]) is None, "one robot to a bay"
    # A bay freed this instant to a robot that waited for it is that robot's, not free.
    first = floor.take("B3")
    second = floor.take("B3")
    points["B3"].release(first)
    assert points["B3"].count == 0 and not second.triggered
    assert amr_flow._claim_free(floor, ["B3"]) is None


def test_a_loaded_robot_joins_the_loop_at_its_nearest_free_bay():
    floor = _Bays()
    spots = {"ST": 0.0, "B0": 30.0, "B1": 10.0, "B2": 5.0, "B3": 20.0}
    floor.fac.locations = {loc: SimpleNamespace(pos=(0.0, 0.0, z)) for loc, z in spots.items()}
    assert _choose(floor, _robot("ST"), left=[0, 1, 2, 3], here=None) == (2, 0)
    floor = _Bays()
    floor.fac.locations = {loc: SimpleNamespace(pos=(0.0, 0.0, z)) for loc, z in spots.items()}
    floor.take("B2")
    assert _choose(floor, _robot("ST"), left=[0, 1, 2, 3], here=None) == (1, 0), "the nearest that is free"


def test_a_loaded_robot_with_no_bay_free_waits_at_home_not_on_the_station(monkeypatch):
    floor = _Bays()
    floor.fac.locations = {loc: SimpleNamespace(pos=(0.0, 0.0, 0.0)) for loc in ("ST", "B0", "B1")}
    robot = _robot("ST")
    drives = []

    def drive(ctx, robot, to_loc, hold_ms, refs, mission, claim=None):
        drives.append((robot.at, to_loc))
        robot.at = to_loc
        return ctx.now, ctx.now, 0, 0
        yield

    monkeypatch.setattr(amr_flow, "_drive", drive)
    taken = [floor.take("B0"), floor.take("B1")]
    floor.free("B1", taken[1], 45_000)
    assert _choose(floor, robot, left=[0, 1], here=None, bays=("B0", "B1")) == (1, 45_000)
    assert drives == [("ST", "HOME")] and floor.held == [("HOME", "BOT-01")], "the station is left free for the next robot"


class _Apron(_Bays):
    """`_Bays` with what a mission needs as far as its induct: the robot's charger and a station
    no inductor is designated to, the day's log, and the board with one mission queued for it."""

    def __init__(self) -> None:
        super().__init__()
        spots = {"HOME": ("CHARGE", 0.0), "ST": ("AMR_STATION", 20.0)}
        self.fac.locations = {
            loc: SimpleNamespace(id=loc, type=kind, zone="PK", pos=(0.0, 0.0, z)) for loc, (kind, z) in spots.items()
        }
        self.pool = SimpleNamespace(of_role=lambda role: [])
        self.log, self.shifts, self.release = EventLog(), None, None
        self.missions = 0
        amr_flow._board(self)
        self._amr_queued = 1

    def next_id(self, kind: str) -> int:
        self.missions += 1
        return self.missions

    def zone_of(self, loc_id: str) -> str:
        return self.fac.locations[loc_id].zone


def _sent_for_nothing(monkeypatch, at: str):
    """A robot standing ``at`` is bound to a mission whose jobs have gone out on another robot;
    returns the day's events and ledger rows."""
    floor = _Apron()

    def drive(ctx, robot, to_loc, hold_ms, refs, mission, claim=None):
        # As `_drive` does on a clear floor: a robot already there does not move, and a move is
        # the robot's event and its mission's travel, half a minute to anywhere.
        if robot.at == to_loc:
            return ctx.now, ctx.now, 0, 0
        move = ctx.log.emit(
            ts=ctx.now, type="AMR_MOVE", actor_id=robot.id, refs=refs, from_loc=robot.at, to_loc=to_loc, dur_ms=30_000,
        )
        mission["events"].append(move["id"])
        mission["travel"] += 30_000
        mission["start"] = min(mission["start"], ctx.now)
        robot.at = to_loc
        return ctx.now + 30_000, ctx.now + 30_000, 0, 0
        yield

    monkeypatch.setattr(amr_flow, "_drive", drive)
    floor.env.process(amr_flow._mission(floor, robot=_robot(at), pack_line=None, strategy=None))
    floor.env.run()
    assert floor._amr_queued == 0, "the mission is no longer queued"
    return floor.log.sorted_events(), floor.log.sorted_handling()


def test_a_robot_that_finds_no_job_left_at_its_induct_books_the_drive_there(monkeypatch):
    """Missions are queued release by release, and a robot takes as many of the most urgent jobs
    as it carries whichever release queued them. So a robot bound to a mission can reach its
    induct with nothing left on the board. Its drive there is in the log, and the ledger books
    it as that mission's row, with no cartons. Left unbooked, a robot whose every mission of
    the day came to nothing worked in the log with no row, and the gate refused the day."""
    events, handling = _sent_for_nothing(monkeypatch, "HOME")
    move, free = events
    assert (move["type"], move["toLoc"], move["actorId"]) == ("AMR_MOVE", "ST", "BOT-01")
    assert (free["type"], free["payload"], free["ts"]) == ("AMR_STATE", {"amrState": "idle"}, 30_000)
    assert validate_mod._ledger_consistency(events, handling) == [], "the gate's ledger checks pass"
    (row,) = handling
    assert (row["id"], row["type"], row["operatorId"], row["qty"]) == (move["refs"]["taskId"], "MISSION", "BOT-01", 0)
    assert row["eventIds"] == [move["id"], free["id"]], "the drive and the robot free again, and nothing else"
    assert (row["assignedTs"], row["startTs"], row["endTs"]) == (0, 0, 30_000)
    assert (row["travelMs"], row["handleMs"]) == (30_000, 0)
    assert "lpn" not in row and "waveId" not in row, "it carried no carton, for no wave"
    assert (row["fromLoc"], row["toLoc"], row["zone"], row["status"], row["equipmentId"]) == ("ST", "ST", "PK", "DONE", "AMR")


def test_a_robot_that_finds_no_job_left_at_the_station_it_stands_at_books_nothing(monkeypatch):
    # It has not moved, so there is no work to book: the log says it is free again, as it did.
    events, handling = _sent_for_nothing(monkeypatch, "ST")
    assert [(e["type"], e["payload"], e["fromLoc"]) for e in events] == [("AMR_STATE", {"amrState": "idle"}, "ST")]
    assert handling == []


def test_robot_cartons_never_pass_through_pack(robot_run):
    _, events, _ = robot_run
    cartons = {c["lpn"] for e in events if e["type"] == "AMR_INDUCT" for c in e["payload"]["cartons"]}
    assert cartons
    packed = {e["refs"].get("lpn") for e in events if e["type"] in ("PACK_START", "TOTE_TO_PACK")}
    assert not cartons & packed
    onto_pallet = {
        e["actorId"] for e in events
        if e["type"] == "PALLETIZE" and str(e.get("toLoc")).startswith("SORT-PALLET") and e["payload"].get("kind") == "CARTON"
    }
    closed = {e["refs"]["lpn"] for e in events if e["type"] == "CARTONIZE" and str(e.get("toLoc")).startswith("AMR-STATION")}
    rode = {e["actorId"] for e in events if e["type"] == "CONVEY"}
    assert onto_pallet and onto_pallet == closed == rode and onto_pallet <= cartons


def test_every_carton_rides_the_belt_run_by_run(robot_run):
    """A carton's ride follows the belt itself: on at its station, along each run in turn
    without cutting a corner, to where the sorter diverts it into its lane. Its roll then
    starts there and stops on the lane, between the sorter and the lane's end."""
    from flows.amr import CARTON_RIDE

    _, events, _ = robot_run
    with _robot_building():
        belt = fac_mod.amr_belt_path()
        lanes = {lane["x"]: lane for lane in fac_mod.amr_sort_lanes()}
    runs = list(zip(belt, belt[1:]))

    def on(point, run) -> bool:
        x, y, z = point
        (x0, z0, h0), (x1, z1, h1) = run
        length = abs(x1 - x0) + abs(z1 - z0)
        t = (abs(x - x0) + abs(z - z0)) / length
        inside = min(x0, x1) - 1e-3 <= x <= max(x0, x1) + 1e-3 and min(z0, z1) - 1e-3 <= z <= max(z0, z1) + 1e-3
        return inside and abs(y - (h0 + (h1 - h0) * t + CARTON_RIDE)) < 2e-3

    conveys = [e for e in events if e["type"] == "CONVEY"]
    rides = {e["actorId"]: e["payload"]["path"] for e in conveys if str(e["fromLoc"]).startswith("AMR-STATION")}
    rolls = {e["actorId"]: e["payload"]["path"] for e in conveys if str(e["fromLoc"]).startswith("SORT-STAND")}
    assert rides and rides.keys() == rolls.keys()
    for lpn, ride in rides.items():
        on_belt = ride[1:]
        assert on(on_belt[0], runs[0]) and on(on_belt[-1], runs[-1])
        for p, q in zip(on_belt, on_belt[1:]):
            assert any(on(p, run) and on(q, run) for run in runs), f"a carton cuts from {p} to {q}"
        roll = rolls[lpn]
        assert roll[0] == on_belt[-1]
        lane = lanes[roll[0][0]]
        x, _, z = roll[-1]
        assert x == lane["x"] and lane["end"] - 1e-3 <= z <= lane["top"] + 1e-3


def test_a_sort_lane_pallet_is_built_in_layers_that_cover_the_deck(robot_run):
    """Cartons go onto a sort lane's pallet in layers that cover the deck (`pallet.stack`), each
    carton in its own place at the size its event gives, each layer on the one below, inside
    the pallet's footprint and build height, and no carton overlaps another. The pallet that
    leaves says how many layers it stands and how high. This small day's pallets close on
    their timeout with a layer or less on them: the layers above the first are checked on a
    day that builds them (`test_pallet.py`)."""
    import pallet

    ctx, events, _ = robot_run
    limits, stack = pallet.limits(), pallet.stack()
    length, height, depth = stack.size()
    placed = [
        e for e in events
        if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "CARTON" and str(e["toLoc"]).startswith("SORT-PALLET")
    ]
    assert placed
    builds: dict = defaultdict(list)
    for e in sorted(placed, key=lambda e: e["ts"]):
        slot = e["payload"]["slot"]
        if slot == 0:
            builds[e["toLoc"]].append([])
        builds[e["toLoc"]][-1].append(e)
    deepest = 0
    for spot, pallets in builds.items():
        px, py, pz = ctx.fac.locations[spot].pos
        for built in pallets:
            boxes = []
            for e in built:
                assert e["payload"]["size"] == [length, height, depth]
                layer = e["payload"]["slot"] // stack.per_layer
                assert layer < stack.layers
                deepest = max(deepest, layer)
                (ax, _, az), (x, y, z) = e["payload"]["path"][-2], e["payload"]["path"][-1]
                # It comes in across the pallet: its size says which way it lies, and the app
                # would turn it again with a last leg that turned.
                assert abs(az - z) > 0.1 and abs(ax - x) < 1e-6
                assert abs(y - (py + pallet.PALLET_DECK + layer * height)) < 1e-3
                assert abs(x - px) + length / 2 <= limits.length_m / 2 + 1e-3 and abs(z - pz) + depth / 2 <= limits.width_m / 2 + 1e-3
                boxes.append((layer, x - length / 2, x + length / 2, z - depth / 2, z + depth / 2))
            for i, a in enumerate(boxes):
                for b in boxes[i + 1:]:
                    if a[0] == b[0]:
                        assert a[2] <= b[1] + 1e-6 or b[2] <= a[1] + 1e-6 or a[4] <= b[3] + 1e-6 or b[4] <= a[3] + 1e-6
    left = [e for e in events if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "PALLET" and str(e.get("fromLoc")).startswith("SORT-PALLET")]
    assert left and all(1 <= e["payload"]["layers"] <= stack.layers for e in left)
    assert all(abs(e["payload"]["stackHeight"] - e["payload"]["layers"] * height) < 1e-6 for e in left)
    assert max(e["payload"]["layers"] for e in left) == deepest + 1


def test_a_palletizer_builds_every_sort_pallet_from_their_own_lanes(robot_run):
    """Every carton goes onto a sort lane's pallet in the hands of a palletizer, who is standing
    at that lane's end and books it as a BUILD row. Cartons waiting on a lane for them each have
    a place of their own."""
    ctx, events, handling = robot_run
    built = {e["id"]: e for e in events if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "CARTON"}
    assert built
    rows = {eid: row for row in handling if row["type"] == "BUILD" for eid in row["eventIds"]}
    at: dict[str, str] = {}
    for rid, home in ctx.pool.start_positions.items() if hasattr(ctx.pool, "start_positions") else ():
        at[rid] = home
    waits: dict[str, list] = defaultdict(list)
    rolled = {e["actorId"]: e for e in events if e["type"] == "CONVEY" and str(e["fromLoc"]).startswith("SORT-STAND")}
    for e in sorted(events, key=lambda e: e["ts"]):
        who = e.get("actorId", "")
        if e["type"] == "PICK_MOVE" and who.startswith("PZ"):
            at[who] = e["toLoc"]
        if e["id"] in built:
            by = e["payload"].get("by", "")
            assert by.startswith("PZ"), f"{e['actorId']} went onto its pallet in no one's hands"
            assert rows.get(e["id"], {}).get("operatorId") == by
            assert at.get(by, e["fromLoc"]) == e["fromLoc"], f"{by} put {e['actorId']} on from another lane"
            roll = rolled[e["actorId"]]
            waits[e["fromLoc"]].append((roll["ts"] + roll["durMs"], e["ts"], roll["payload"]["path"][-1][2]))
    for lane, spans in waits.items():
        for i, (a0, a1, az) in enumerate(spans):
            for b0, b1, bz in spans[i + 1:]:
                if a0 < b1 and b0 < a1:
                    assert abs(az - bz) > 0.4, f"two cartons wait at one place on {lane}"


def robot_moves_overlapping(events) -> list[str]:
    """Robots that set off on a move before their last one ended: a jump on screen."""
    last: dict[str, int] = {}
    out = []
    for e in sorted(events, key=lambda e: e["ts"]):
        who = e.get("actorId", "")
        if not who.startswith("BOT") or "path" not in (e.get("payload") or {}):
            continue
        if e["ts"] < last.get(who, 0):
            out.append(f"{who} at {e['ts']}")
        last[who] = e["ts"] + e.get("durMs", 0)
    return out


def test_a_robot_never_sets_off_before_it_arrives(robot_run):
    """Every robot move starts after the one before it ended, a queue's moves up included."""
    _, events, _ = robot_run
    assert robot_moves_overlapping(events) == []


def test_a_robot_day_passes_the_robot_checks(robot_run):
    _, events, _ = robot_run
    assert validate_mod._robots(events) == []


def test_the_robot_checks_find_a_carton_left_aboard(robot_run):
    _, events, _ = robot_run
    first = next(e for e in events if e["type"] == "AMR_DROPOFF")
    broken = [e for e in events if e is not first]
    assert any("never taken off" in p for p in validate_mod._robots(broken))


def test_the_robot_checks_find_an_overloaded_robot(robot_run):
    _, events, _ = robot_run
    broken = copy.deepcopy(events)
    induct = next(e for e in broken if e["type"] == "AMR_INDUCT")
    induct["payload"]["cartons"] += [{**induct["payload"]["cartons"][0], "lpn": f"CTNX{i}"} for i in range(4)]
    assert any("holds 4" in p for p in validate_mod._robots(broken))


def test_the_robot_checks_find_a_pick_before_the_robot_arrived(robot_run):
    _, events, _ = robot_run
    broken = copy.deepcopy(events)
    pick = next(e for e in broken if e["type"] == "PICK_CONFIRM" and (e.get("payload") or {}).get("robot"))
    pick["ts"] -= 10 * 60_000
    assert any("is not parked there" in p for p in validate_mod._robots(broken))


def test_the_robot_checks_find_two_robots_on_one_point(robot_run):
    _, events, _ = robot_run
    broken = copy.deepcopy(events)
    # Each robot's stays: the move that brought it to a point, and until its next move. Two
    # stays of different robots that overlap in time are sent to one point; that is the defect.
    moves = [e for e in broken if e["type"] in ("AMR_MOVE", "EQUIPMENT_PARK") and e.get("actorId", "").startswith("BOT")]
    stays = []
    for i, e in enumerate(moves):
        nxt = next((m for m in moves[i + 1:] if m["actorId"] == e["actorId"]), None)
        if e["type"] == "AMR_MOVE" and nxt is not None:
            stays.append((e, e["ts"] + e["durMs"], nxt["ts"]))
    a, b = next(
        (a, b) for a in stays for b in stays
        if a[0]["actorId"] != b[0]["actorId"] and a[1] < b[1] < a[2] and a[0]["toLoc"] != b[0]["toLoc"]
    )
    b[0]["toLoc"] = a[0]["toLoc"]
    assert any("both stand on" in p for p in validate_mod._robots(broken))


def test_a_point_is_not_freed_while_its_unit_still_stands_there(robot_run):
    # A robot bound to a job gives up its stand at once, but waits on it for an induct; the
    # release came a moment after its hold and freed the stand, and a second robot was sent
    # onto it. Only leaving frees a held point.
    ctx, _, _ = robot_run
    now = ctx.now
    ctx.face_slot("TEST-STAND", now, 60_000)
    ctx.hold_point("TEST-STAND", "BOT-01")
    ctx.face_release("TEST-STAND", now)
    assert ctx.face_peek("TEST-STAND", now) > now
    ctx._leave_face("BOT-01", now + 5_000)
    assert ctx.face_peek("TEST-STAND", now + 70_000) == now + 70_000


def _truck_drops(events):
    """Each replenishment dropped at a robot bay, with its truck's next move."""
    moves = defaultdict(list)
    for e in events:
        if e["type"] in ("REPLEN_ASSIGN", "REPLEN_MOVE", "EQUIPMENT_PARK") and not e["actorId"].startswith("BOT"):
            moves[e["actorId"]].append(e)
    return [
        (e, nxt)
        for ms in moves.values()
        for e, nxt in zip(ms, ms[1:] + [None])
        if e["type"] == "REPLEN_MOVE" and validate_mod._bay(e["toLoc"]) != e["toLoc"]
    ]


def test_a_truck_steps_off_a_robot_bay_the_moment_its_drop_is_done(robot_run):
    # Waiting at the bay for its next task, a truck held the bay from the robots behind it.
    _, events, _ = robot_run
    confirmed = {e["refs"]["taskId"]: e["ts"] for e in events if e["type"] == "REPLEN_CONFIRM"}
    drops = _truck_drops(events)
    assert drops, "the day replenishes robot bays, so the check compared something"
    for move, nxt in drops:
        assert nxt is not None and nxt["type"] == "EQUIPMENT_PARK" and nxt["fromLoc"] == move["toLoc"], move["id"]
        assert nxt["ts"] == confirmed[move["refs"]["taskId"]], move["id"]


def test_a_truck_drives_down_the_middle_of_a_robot_aisle(robot_run):
    # Keeping right, a lift truck runs 0.6 m from the rack, where robots stand at the bays.
    ctx, events, _ = robot_run
    drops = _truck_drops(events)
    assert drops
    with _robot_building():
        xs = fac_mod.travel_aisle_xs()
        for move, _ in drops:
            face = ctx.fac.locations[move["toLoc"]]
            centre = xs[face.aisle + 1 if face.pos[0] > fac_mod.rack_block_x(face.aisle) else face.aisle]
            path = move["payload"]["path"]
            assert any(abs(p[0] - centre) < 0.02 and abs(p[2] - face.pos[2]) < 1.0 for p in path), move["id"]


def test_the_robot_checks_find_a_truck_at_a_robots_bay(robot_run):
    _, events, _ = robot_run
    broken = copy.deepcopy(events)
    robots = [e for e in broken if e["type"] in ("AMR_MOVE", "EQUIPMENT_PARK") and e["actorId"].startswith("BOT")]
    stays = []
    for i, e in enumerate(robots):
        nxt = next((m for m in robots[i + 1:] if m["actorId"] == e["actorId"]), None)
        if e["type"] == "AMR_MOVE" and validate_mod._bay(e["toLoc"]) != e["toLoc"] and nxt is not None:
            stays.append((e["toLoc"], e["ts"] + e["durMs"], nxt["ts"]))
    loc, r0, r1 = next(stay for stay in stays if stay[2] - stay[1] > 4_000)
    move, nxt = next((move, nxt) for move, nxt in _truck_drops(broken) if nxt is not None)
    # The truck's drop moved onto that robot's bay, arriving a second after it and leaving a
    # second later.
    move["toLoc"], move["ts"], nxt["ts"] = loc, r0 + 1_000 - move["durMs"], r0 + 2_000
    assert any("both at" in p for p in validate_mod._robots(broken))


def test_robots_need_a_robot_module():
    base = config_mod.SimulationConfig()
    roster = dataclasses.replace(base.policy.roster, robots=4, zone_pickers=2, inductors=1)
    config_mod.set_active(dataclasses.replace(base, policy=dataclasses.replace(base.policy, roster=roster)))
    try:
        with pytest.raises(fac_mod.LayoutError):
            fac_mod.build_facility()
    finally:
        config_mod.set_active(config_mod.SimulationConfig())


def test_a_conventional_building_has_no_robot_fixtures(built_facility):
    kinds = {loc.type for loc in built_facility.locations.values()}
    assert not kinds & {"AMR_PICK_STAND", "AMR_STATION", "AMR_STATION_STAND", "SORT_PALLET"}


def test_the_conventional_ledger_types_are_unchanged():
    # The set every day must cover; robot task types live apart so a conventional day still does.
    assert not set(AMR_LEDGER_TASK_TYPES) & set(LEDGER_TASK_TYPES)
