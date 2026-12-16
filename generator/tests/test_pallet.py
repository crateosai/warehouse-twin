"""What one outbound pallet holds (`pallet.py`).

The rule first, by itself: a pallet of cartons closes on cube or on weight, whichever comes
first, and the plan counts pallets by running a truck's cartons through the same rule. Then
days as the generator writes them. A store day on a small pallet, so its pallets close on the
limit and stand two layers: none is over, a carton stands in its own place, and the floor
builds the pallets the plan counted. The default day on a low weight limit: a pack stand's
pallets close on the limit, an order's cases take the share of a pallet their items'
cases-per-pallet give them, and a full-pallet line moves one pallet at a time and counts as
one line.
"""

import dataclasses
import gzip
import json
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import simpy

import config as config_mod
import demand as demand_mod
import facility as fac_mod
import generate as gen
import flows.equipment as equipment_flow
import pallet
import standards as standards_mod
from events import EventLog
from flows import amr as amr_flow
from flows import asrs as asrs_flow
from flows import outbound
from flows import trucks as trucks_flow
from sim import SimContext, build_pool, default_start_positions

STUDIES = Path(__file__).resolve().parent.parent / "studies"

#: The weight a pallet of cartons takes on the default day these tests generate (`mixed_run`).
MIXED_MAX_KG = 60.0


def _limits(**changes) -> config_mod.PalletConfig:
    cfg = config_mod.SimulationConfig()
    limits = dataclasses.replace(cfg.policy.pallet, **changes)
    config_mod.set_active(dataclasses.replace(cfg, policy=dataclasses.replace(cfg.policy, pallet=limits)))
    return limits


def _fill(kg: float) -> pallet.Load:
    """A pallet built of standard cartons of this weight until the next does not fit."""
    load = pallet.Load()
    while load.takes(pallet.carton_litres(), kg):
        load.add(pallet.carton_litres(), kg)
        assert load.cartons < 1000
    return load


def test_the_default_pallet_is_48_by_40_built_60_inches_at_85_percent_and_1500_pounds():
    limits = config_mod.PalletConfig()
    assert (limits.length_m, limits.width_m, limits.build_height_m) == (1.219, 1.016, 1.524)
    assert limits.fill == 0.85 and limits.max_kg == 680.0
    assert limits.litres == pytest.approx(1604.4, abs=0.1)
    assert pallet.carton_litres() == pytest.approx(30.0)


@pytest.mark.parametrize("length, width", [(1.2, 0.35), (0.35, 1.2)])
def test_narrow_pallet_excludes_the_orientation_that_overhangs(monkeypatch, length, width):
    limits = config_mod.PalletConfig(length_m=length, width_m=width, build_height_m=0.5, fill=1)
    monkeypatch.setattr(pallet, "limits", lambda: limits)
    stack = pallet.stack()
    assert (stack.per_layer, stack.layers, stack.places) == (3, 2, 6)
    along, across = stack.footprint()
    assert along <= length + 1e-9 and across <= width + 1e-9
    assert _fill(kg=1).cartons == 6
    assert pallet.count([(pallet.carton_litres(), 1)] * 7) == 2
    assert pallet.needed(7, 7) == 2


def test_a_pallet_of_light_cartons_closes_on_cube():
    load = _fill(kg=5.0)
    # 1,604 litres of pallet over 30 litres of carton.
    assert load.cartons == 53
    assert load.litres <= pallet.limits().litres < load.litres + pallet.carton_litres()
    assert load.kg < pallet.limits().max_kg
    assert load.full()


def test_a_pallet_of_heavy_cartons_closes_on_weight_first():
    load = _fill(kg=14.0)
    # 680 kg over 14 kg: the 49th carton would take it over.
    assert load.cartons == 48
    assert load.kg <= pallet.limits().max_kg < load.kg + 14.0
    assert load.litres + pallet.carton_litres() <= pallet.limits().litres
    # By cube it has room, so it stays open until a carton does not fit.
    assert not load.full()
    assert load.takes(pallet.carton_litres(), 8.0) and not load.takes(pallet.carton_litres(), 8.1)


def test_an_empty_pallet_takes_any_carton():
    limits = pallet.limits()
    load = pallet.Load()
    assert load.takes(limits.litres * 3, limits.max_kg * 3)
    load.add(limits.litres * 3, limits.max_kg * 3)
    assert load.full() and not load.takes(pallet.carton_litres(), 1.0)


def test_freight_bigger_than_its_box_takes_its_own_cube():
    assert pallet.carton_cube(12.0) == pallet.carton_litres()
    assert pallet.carton_cube(410.0) == 410.0
    load = pallet.Load()
    for _ in range(3):
        assert load.takes(410.0, 20.0)
        load.add(410.0, 20.0)
    assert not load.takes(410.0, 20.0)


def test_the_plan_counts_the_pallets_the_rule_builds_of_a_trucks_cartons():
    box = pallet.carton_litres()
    assert pallet.count([]) == 0
    assert pallet.count([(box, 3.0)]) == 1
    assert pallet.count([(box, 5.0)] * 53) == 1
    assert pallet.count([(box, 5.0)] * 54) == 2
    # Whole cartons: 97 of 14 kg are 1,358 kg, under two pallets' weight, and a 49th does not
    # fit a pallet that holds 48, so they are three.
    assert _fill(14.0).cartons == 48
    assert pallet.count([(box, 14.0)] * 97) == 3
    # The order counts: a pallet closed on weight and the next on cube leave five over.
    assert pallet.count([(box, 14.0)] * 48 + [(box, 11.8)] * 58) == 3
    # A carton over the limit by itself is still one pallet.
    assert pallet.count([(box, 700.0)]) == 1
    assert pallet.count([(900.0, 20.0), (900.0, 20.0)]) == 2


def test_cartons_known_only_as_a_number_are_counted_whole_too():
    assert pallet.needed(0, 0.0) == 0
    assert pallet.needed(1, 3.0) == 1
    assert pallet.needed(53, 400.0) == 1
    assert pallet.needed(54, 400.0) == 2
    assert pallet.needed(40, 680.0) == 1
    assert pallet.needed(40, 681.0) == 2
    assert pallet.needed(120, 1500.0) == 3
    assert pallet.needed(97, 1358.0) == 3
    assert pallet.needed(1, 700.0) == 1


def test_the_stack_covers_the_deck_inside_the_footprint_and_the_build_height():
    limits, stack = pallet.limits(), pallet.stack()
    assert (stack.across, stack.deep, stack.layers, stack.turned) == (3, 3, 6, False)
    along, up, across = stack.size()
    places = [stack.place(slot) for slot in range(stack.places)]
    assert len(set(places)) == stack.places
    for layer, x, z in places:
        assert abs(x) + along / 2 <= limits.length_m / 2 + 1e-9
        assert abs(z) + across / 2 <= limits.width_m / 2 + 1e-9
        assert (layer + 1) * up <= limits.build_height_m + 1e-9
    # A layer is filled before the next is started.
    assert [layer for layer, _, _ in places] == sorted(layer for layer, _, _ in places)


def test_the_carton_turns_where_more_fit_a_layer_that_way():
    _limits(length_m=1.25, width_m=0.8)
    stack = pallet.stack()
    # Lengthways three by two; turned, four by two.
    assert (stack.across, stack.deep, stack.turned) == (4, 2, True)
    assert stack.size() == (0.3, 0.25, 0.4)


def test_the_limits_are_the_sites_to_set():
    _limits(max_kg=300.0)
    assert _fill(kg=14.0).cartons == 21
    _limits(build_height_m=1.0, fill=1.0)
    # Four layers of nine stand in a metre, though the cube would take forty.
    assert pallet.stack().layers == 4 and _fill(kg=1.0).cartons == 36
    cfg = config_mod.load_config(None)
    overlaid = config_mod._overlay(cfg, {"policy": {"pallet": {"max_kg": 450, "fill": 0.8}}}, "")
    assert (overlaid.policy.pallet.max_kg, overlaid.policy.pallet.fill) == (450.0, 0.8)


@pytest.mark.parametrize("changes", [
    {"max_kg": 0}, {"length_m": -1.0}, {"build_height_m": 0}, {"fill": 0}, {"fill": 1.2},
    {"max_kg": float("nan")}, {"length_m": float("inf")}, {"fill": float("nan")},
    # A pallet that cannot take one shipping carton: too low, too small, or with no cube.
    {"build_height_m": 0.2}, {"length_m": 0.35, "width_m": 0.25}, {"build_height_m": 0.3, "fill": 0.01},
])
def test_a_limit_that_cannot_be_is_refused(changes):
    with pytest.raises(config_mod.ConfigError) as error:
        dataclasses.replace(config_mod.PalletConfig(), **changes)
    assert "policy.pallet" in str(error.value)


def test_a_config_that_still_names_the_count_is_told_what_replaced_it(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"policy": {"times": {"cartons_per_pallet": 16}}}))
    with pytest.raises(config_mod.ConfigError) as error:
        config_mod.load_config(path)
    assert "policy.times.cartons_per_pallet is no longer a setting" in str(error.value)
    assert "policy.pallet" in str(error.value)


def test_a_pallet_block_that_is_not_an_object_is_refused(tmp_path):
    path = tmp_path / "bare.json"
    path.write_text(json.dumps({"policy": {"pallet": 5}}))
    with pytest.raises(config_mod.ConfigError) as error:
        config_mod.load_config(path)
    assert "policy.pallet is a block of settings" in str(error.value)


def test_a_carton_that_closes_two_pallets_wraps_the_one_before_first():
    """One landing can close the pallet before and its own. They wrap in that order every
    run: a day is the same bundle each time it is generated."""
    config_mod.set_active(config_mod.SimulationConfig())
    env = SimpleNamespace(process=lambda gen: gen, timeout=lambda ms: ms)
    line = outbound.PalletizeLine(SimpleNamespace(env=env, tasks=[], now=0), yard=None, staged=[], on_staged=None)
    wrapped = []
    line._wrap = lambda cartons, closed_at, on_lifted=None: wrapped.append(cartons[0].group)
    built = lambda group, seals=(): outbound.BuiltCarton(  # noqa: E731
        carton=f"C-{group}", order=None, wave_id="W", build_loc="B", group=group, at=0, units=1, seals=list(seals),
    )
    for first, second in (("PB-9#A#0", "PB-9#A#1"), ("PB-1#Z#5", "PB-1#Z#6"), ("b", "a"), ("a", "b")):
        wrapped.clear()
        line.carton(built(first))
        line.carton(built(second, seals=[(first, 1), (second, 1)]))
        assert wrapped == [first, second]


def test_a_pack_stand_rolls_its_pallet_on_cube_on_weight_and_on_the_timeout():
    station = outbound.PackStation(loc_id="PACK-01", queue_ids=[], packer="P1", free_at=0, build_loc="BUILD-01")
    box, minute = pallet.carton_litres(), 60_000
    placed = [station.slot_for("CAR-NDX", at, box, 14.0, 12 * minute) for at in range(49)]
    # 48 cartons of 14 kg on the first pallet; the 49th does not fit and closes it.
    assert [key for key, *_ in placed[:48]] == ["BUILD-01#CAR-NDX#0"] * 48
    assert [slot for _, slot, *_ in placed] == [*range(48), 0]
    assert all(seals == [] for *_, seals in placed[:48])
    assert placed[48][0] == "BUILD-01#CAR-NDX#1" and placed[48][3] == [("BUILD-01#CAR-NDX#0", 48)]
    # Light cartons fill a pallet by cube: the 53rd closes its own.
    light = [station.slot_for("CAR-ATL", at, box, 2.0, 12 * minute) for at in range(54)]
    assert light[52][3] == [("BUILD-01#CAR-ATL#0", 53)] and light[53][:2] == ("BUILD-01#CAR-ATL#1", 0)
    # A pallet left building past its timeout is the stand's to wrap; the next carton starts another.
    late = station.slot_for("CAR-NDX", 13 * minute, box, 2.0, 12 * minute)
    assert late[0] == "BUILD-01#CAR-NDX#2" and late[1] == 0 and late[3] == []


def test_cases_take_the_share_of_a_pallet_their_item_gives_them():
    skus = {
        "A": SimpleNamespace(units_per_case=6, cases_per_pallet=40),
        "B": SimpleNamespace(units_per_case=12, cases_per_pallet=20),
    }
    assert pallet.case_share(skus["A"], 60) == pytest.approx(0.25)
    assert pallet.case_share(skus["B"], 13) == pytest.approx(0.1)
    assert pallet.pallet_units(skus["A"]) == 240
    ctx = SimpleNamespace(master=SimpleNamespace(skus=skus))
    line = lambda sku, qty: SimpleNamespace(sku=sku, qty=qty)  # noqa: E731
    lines = [line("A", 120), line("B", 120), line("B", 12), line("A", 480), line("A", 6)]
    built = outbound._case_pallets(ctx, lines)
    # Half a pallet and half a pallet; then a case that does not fit starts the next; a line of
    # two pallets rides alone and is not split.
    assert [[(l.sku, l.qty) for l in group] for group in built] == [
        [("A", 120), ("B", 120)], [("B", 12)], [("A", 480)], [("A", 6)],
    ]
    assert outbound._case_pallets(ctx, []) == []


# -- a store day on a small pallet, as the generator writes it ------------------------------------

#: The default pallet entered the other way round and built 0.5 m high: the carton turns to
#: cover the deck, a pallet takes 17 cartons by cube, and they stand two layers of nine.
SMALL_PALLET = {"length_m": 1.016, "width_m": 1.219, "build_height_m": 0.5}


@pytest.fixture(scope="module")
def small_pallet_day(tmp_path_factory):
    """One small store day of the robot building on the small pallet, written by the generator
    after its invariant gate passed: a truck's cartons are two or three pallets of it."""
    root = tmp_path_factory.mktemp("small-pallet-day")
    cfg = json.loads((STUDIES / "asrs-amr.json").read_text())
    scenario = json.loads((STUDIES / "asrs-amr.robots.json").read_text())
    cfg["world"]["orders"] = 18
    cfg["world"]["demand"].update(routes=1, departures_per_route=3)
    cfg["policy"]["shifts"]["late_crew"] = {
        "zone_pickers": 5, "inductors": 1, "replen_trucks": 1, "palletizers": 1, "shippers": 1, "loaders": 1,
    }
    cfg["policy"]["pallet"] = SMALL_PALLET
    scenario["policy"]["roster"].update(robots=6, zone_pickers=10, inductors=2, replen_trucks=2)
    (root / "config.json").write_text(json.dumps(cfg))
    (root / "scenario.json").write_text(json.dumps(scenario))
    try:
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

    return json.loads((root / "bundle" / "meta.json").read_text()), read("master.json.gz"), read("events.json.gz")


@pytest.fixture
def small_pallet():
    limits = _limits(**SMALL_PALLET)
    yield limits, pallet.stack()
    config_mod.set_active(config_mod.SimulationConfig())


def _pallets_of_cartons(events):
    return [e for e in events if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "PALLET" and "consumed" in e["payload"]]


def _cartons_placed(events):
    return {e["actorId"]: e for e in events if e["type"] == "PALLETIZE" and e["payload"].get("kind") == "CARTON"}


def test_a_store_days_pallets_close_on_the_limit_and_none_is_over_it(small_pallet_day, small_pallet):
    _, _, events = small_pallet_day
    limits, stack = small_pallet
    assert (stack.across, stack.deep, stack.layers, stack.turned) == (3, 3, 2, True)
    by_cube = int(limits.litres / pallet.carton_litres())
    assert by_cube == 17 < stack.places
    left, placed = _pallets_of_cartons(events), _cartons_placed(events)
    assert left
    for e in left:
        cartons = [placed[lpn] for lpn in e["payload"]["consumed"]]
        assert e["payload"]["cartons"] == len(cartons) <= by_cube
        assert sorted(c["payload"]["slot"] for c in cartons) == list(range(len(cartons)))
        assert e["payload"]["kg"] == pytest.approx(sum(c["payload"]["kg"] for c in cartons), abs=0.5)
        assert e["payload"]["litres"] == pytest.approx(sum(c["payload"]["litres"] for c in cartons), abs=0.5)
        assert e["payload"]["kg"] <= limits.max_kg + 0.5 and e["payload"]["litres"] <= limits.litres + 0.5
        assert e["payload"]["layers"] == max(c["payload"]["slot"] for c in cartons) // stack.per_layer + 1
        assert e["payload"]["stackHeight"] == pytest.approx(e["payload"]["layers"] * stack.size()[1])
        assert e["payload"]["stackHeight"] <= limits.build_height_m
        assert e["payload"]["stackFootprint"] == pytest.approx(list(stack.footprint()))
    # The limit is what closed them: most pallets of the day are full by cube.
    full = [e for e in left if e["payload"]["cartons"] == by_cube]
    assert len(full) >= len(left) // 2 and all(e["payload"]["layers"] == 2 for e in full)


def test_a_carton_stands_in_its_own_place_inside_the_pallets_footprint(small_pallet_day, small_pallet):
    """As the app draws it: at ``size``, along the pallet, up and across, after a last leg
    that runs across the pallet and so does not turn the carton again."""
    _, master, events = small_pallet_day
    limits, stack = small_pallet
    along, up, across = stack.size()
    assert (along, across) == (pallet.CARTON_DIMS[1], pallet.CARTON_DIMS[0]), "the carton lies turned"
    spots = {loc_id: loc["pos"] for loc_id, loc in master["locations"].items()}
    placed = _cartons_placed(events)
    upper = 0
    for e in _pallets_of_cartons(events):
        boxes = []
        for lpn in e["payload"]["consumed"]:
            c = placed[lpn]
            assert c["payload"]["size"] == [along, up, across]
            layer = c["payload"]["slot"] // stack.per_layer
            upper += layer > 0
            (ax, _, az), (x, y, z) = c["payload"]["path"][-2], c["payload"]["path"][-1]
            assert ax == x and abs(az - z) > 0.1, "the last leg runs across the pallet"
            px, py, pz = spots[c["toLoc"]]
            assert y == pytest.approx(py + pallet.PALLET_DECK + layer * up, abs=1e-3)
            assert abs(x - px) + along / 2 <= limits.length_m / 2 + 1e-3
            assert abs(z - pz) + across / 2 <= limits.width_m / 2 + 1e-3
            boxes.append((layer, x - along / 2, x + along / 2, z - across / 2, z + across / 2))
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                if a[0] == b[0]:
                    assert a[2] <= b[1] + 1e-6 or b[2] <= a[1] + 1e-6 or a[4] <= b[3] + 1e-6 or b[4] <= a[3] + 1e-6
    assert upper > 20, "the day should stand cartons on a second layer"


def test_the_floor_builds_the_pallets_the_plan_counted_for_each_truck(small_pallet_day):
    """No timer cuts a pallet short while its truck's freight is coming, so a truck's pallets
    are the ones its staged-by time was planned on."""
    meta, master, events = small_pallet_day
    truck_of = {oid: tid for tid, truck in master["trucks"].items() for oid in truck["orderIds"]}
    built = defaultdict(int)
    for e in _pallets_of_cartons(events):
        built[truck_of[e["refs"]["orderId"]]] += 1
    planned = {tid: truck["pallets"] for tid, truck in meta["standards"]["trucks"].items()}
    assert set(planned) == set(master["trucks"]) and sum(planned.values()) >= 7
    assert dict(built) == planned


# -- a truck's pallets at a sort lane's end, by themselves ----------------------------------------

HOUR = 3_600_000


class _Floor:
    """What `LanePallets` reads of a day: the clock, the trucks and the tasks it starts."""

    def __init__(self, cartons_of_order: dict[str, int], staged_by: int) -> None:
        self.env = simpy.Environment()
        self.tasks = []
        truck = SimpleNamespace(order_ids=list(cartons_of_order), staged_by=staged_by, departs=staged_by + HOUR)
        orders = {oid: SimpleNamespace(id=oid, truck_id="TRK-1") for oid in cartons_of_order}
        self.master = SimpleNamespace(trucks={"TRK-1": truck}, orders=orders)
        self.trucks = trucks_flow.Trucks(self.master)
        for oid, cartons in cartons_of_order.items():
            self.trucks.released_order(oid, cartons)
        self.lane = trucks_flow.LanePallets(self, SimpleNamespace(spots=("SPOT-A", "SPOT-B")))
        self.wrapped: list[tuple[int, int]] = []

    @property
    def now(self) -> int:
        return int(self.env.now)

    def _wrap(self, cartons, closed_at, on_lifted=None) -> None:
        self.wrapped.append((closed_at, len(cartons)))

    def carton(self, order_id: str) -> None:
        """One carton of the order reaches the lane's end and is set on its truck's pallet."""
        step = self.lane.claim(self.master.orders[order_id], pallet.carton_litres(), 5.0)
        try:
            next(step)
        except StopIteration as claimed:
            (key, _, _), _ = claimed.value
        else:
            raise AssertionError("the carton waited for a spot")
        self.lane.land(SimpleNamespace(group=key), self)


def test_a_trucks_pallet_closes_when_its_last_carton_is_set_aside():
    """The truck's last carton came up empty after the others were on the pallet. No landing is
    left to close the pallet, so the set-aside does: it does not stand until the truck's cut."""
    floor = _Floor({"ORD-1": 2, "ORD-2": 1}, staged_by=8 * HOUR)
    floor.carton("ORD-1")
    floor.carton("ORD-1")
    assert floor.wrapped == []
    floor.trucks.set_aside("ORD-2")
    assert floor.wrapped == [(0, 2)]


def test_a_trucks_pallet_stays_open_to_its_cut_and_one_started_after_closes_on_the_timeout():
    cut, timeout = 2 * HOUR, config_mod.active().policy.times.build_timeout_ms
    assert timeout < HOUR
    floor = _Floor({"ORD-1": 3}, staged_by=cut)
    floor.carton("ORD-1")
    # The build timeout runs out with freight still to come, and the pallet stays open.
    floor.env.run(until=cut - 1)
    assert floor.wrapped == []
    floor.env.run(until=cut + 1)
    assert floor.wrapped == [(cut, 1)]
    # A carton after the cut starts the truck's next pallet, which the timeout closes.
    floor.carton("ORD-1")
    floor.env.run(until=cut + 1 + timeout - 1)
    assert floor.wrapped == [(cut, 1)]
    floor.env.run(until=cut + 1 + timeout + 1)
    assert floor.wrapped == [(cut, 1), (cut + 1 + timeout, 1)]


@pytest.mark.parametrize("roster, by_path", [
    ({"cart_pickers": 4}, True),
    ({"robots": 4, "zone_pickers": 4}, True),
    ({}, False),
])
def test_the_plan_cartonizes_a_trucks_orders_as_the_building_will(monkeypatch, roster, by_path):
    """In pick-path order where a cart or a robot fills the cartons, and in line order
    anywhere else. A building with no pick module has no pick path to ask for."""
    cfg = config_mod.SimulationConfig()
    config_mod.set_active(dataclasses.replace(
        cfg, policy=dataclasses.replace(cfg.policy, roster=dataclasses.replace(cfg.policy.roster, **roster)),
    ))
    sku = SimpleNamespace(dims=(0.1, 0.1, 0.1), weight=1.0)
    lines = [SimpleNamespace(id=f"L{n}", sku="SKU-1", qty=n, pick_type="EACH") for n in (1, 2, 3)]
    master = SimpleNamespace(orders={"ORD-1": SimpleNamespace(lines=lines)}, skus={"SKU-1": sku})
    asked = []
    monkeypatch.setattr(outbound, "_stops_for", lambda ctx, each: [SimpleNamespace(payload=line) for line in each])

    def path(ctx, stops):
        asked.append(len(stops))
        return stops[::-1]

    monkeypatch.setattr(amr_flow, "pick_sequence", path)
    seen = []

    def one_carton_a_line(each, skus, cfg):
        seen.extend(line.id for line, _ in each)
        return [[pair] for pair in each]

    monkeypatch.setattr(asrs_flow, "cartonize", one_carton_a_line)
    freight = standards_mod.truck_freight(SimpleNamespace(master=master), SimpleNamespace(order_ids=["ORD-1"]))
    assert seen == (["L3", "L2", "L1"] if by_path else ["L1", "L2", "L3"])
    assert asked == ([3] if by_path else [])
    assert [kg for _, kg in freight] == ([3.0, 2.0, 1.0] if by_path else [1.0, 2.0, 3.0])


def test_a_store_route_day_is_planned_in_a_building_with_no_pick_module(tmp_path):
    """The standard building has no cart, robot or shuttle module. Its store-route day with
    standards on still plans each truck's pallets, in line order."""
    cfg = {
        "world": {"orders": 20, "skus": 600, "demand": {"book": "store", "routes": 1, "departures_per_route": 2}},
        "policy": {"standards": {"on": True}},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    try:
        code = gen.main(["--quiet", "--seed", "7", "--config", str(tmp_path / "config.json"), "--out", str(tmp_path / "bundle")])
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())
    assert code == 0
    planned = json.loads((tmp_path / "bundle" / "meta.json").read_text())["standards"]["trucks"]
    assert len(planned) == 2 and all(truck["pallets"] >= 1 for truck in planned.values())


# -- the default day, as the generator writes it -------------------------------------------------


@pytest.fixture(scope="module")
def mixed_run():
    """A small default day with the whole item range, so its orders have each, case and
    full-pallet lines. Its pallets of cartons take ``MIXED_MAX_KG``, so a pack stand's pallet
    closes on weight before its build timeout does."""
    _limits(max_kg=MIXED_MAX_KG)
    rng = np.random.default_rng(17)
    fac = fac_mod.build_facility()
    master = demand_mod.build_master(rng, fac, sku_count=800, order_count=220, asn_count=3)
    # Items picked by the case stand four cases to a pallet here, so an order's cases come to
    # more than one pallet and the day shows them split.
    for sku_id, sku in master.skus.items():
        if sku.pick_unit == "CASE":
            master.skus[sku_id] = dataclasses.replace(sku, cases_per_pallet=4)
    # Every other item picked by the pallet has one pallet on hand, so a line of two finds
    # stock for one pull and its second is never sent.
    by_pallet = sorted(sku_id for sku_id, sku in master.skus.items() if sku.pick_unit == "PALLET")
    for sku_id in by_pallet[::2]:
        for block in master.bulk_of_sku.get(sku_id, []):
            master.inventory[master.inv_key(block, sku_id)] = pallet.pallet_units(master.skus[sku_id])
    log = EventLog()
    bays = equipment_flow.assign_bays(fac, master)
    pool = build_pool(master, fac, default_start_positions(master, fac, bays), demand_mod.WINDOW_START)
    ctx = SimContext(fac=fac, master=master, log=log, rng=rng, pool=pool, inv=dict(master.inventory))
    ctx.charge_bays = bays
    gen.run_simulation(ctx, routing="serpentine", say=lambda *a, **k: None)
    return ctx, log.sorted_events()


def test_a_pack_stands_pallets_close_on_the_limit_and_none_is_over_it(mixed_run):
    ctx, events = mixed_run
    limits, stack = _limits(max_kg=MIXED_MAX_KG), pallet.stack()
    timeout = config_mod.active().policy.times.build_timeout_ms
    left, placed = _pallets_of_cartons(events), _cartons_placed(events)
    assert left
    chains = defaultdict(list)
    for e in left:
        cartons = [placed[lpn] for lpn in e["payload"]["consumed"]]
        assert e["payload"]["cartons"] == len(cartons) <= stack.places
        assert e["payload"]["kg"] == pytest.approx(sum(c["payload"]["kg"] for c in cartons), abs=0.5)
        # A pallet takes any first carton, so one carton may be over a limit by itself.
        if len(cartons) > 1:
            assert e["payload"]["kg"] <= limits.max_kg + 0.5
            assert e["payload"]["litres"] <= limits.litres + 0.5
        assert 1 <= e["payload"]["layers"] <= stack.layers
        first = min(cartons, key=lambda c: c["ts"])
        carrier = ctx.master.carrier_of_order[first["refs"]["orderId"]]
        chains[e["fromLoc"], carrier].append((first, e))
    # A stand builds one pallet a carrier. Where the next one's first carton came well inside
    # the build timeout of this one's, the timer did not close this one: that carton did not fit.
    on_the_limit = 0
    for chain in chains.values():
        chain.sort(key=lambda pair: pair[0]["ts"])
        for (first, e), (after, _) in zip(chain, chain[1:]):
            if after["ts"] - first["ts"] <= timeout // 2:
                on_the_limit += 1
                assert (
                    e["payload"]["kg"] + after["payload"]["kg"] > limits.max_kg
                    or e["payload"]["litres"] + after["payload"]["litres"] > limits.litres
                )
    assert on_the_limit >= 5, "the day should close some pallets on the limit, not all on the timer"


def test_an_orders_case_lines_go_on_pallets_in_line_order_each_line_whole(mixed_run):
    ctx, events = mixed_run
    skus = ctx.master.skus
    by_pallet = defaultdict(list)
    for e in events:
        if e["type"] == "PICK_CONFIRM" and e["payload"].get("pickType") == "CASE":
            by_pallet[e["refs"]["lpn"]].append(e)
    assert by_pallet
    pallets_of_order = defaultdict(set)
    for lpn, picks in by_pallet.items():
        lines = {e["refs"]["orderLineId"] for e in picks}
        assert len({e["refs"]["orderId"] for e in picks}) == 1
        pallets_of_order[picks[0]["refs"]["orderId"]].add(lpn)
        ordered = sum(
            pallet.case_share(skus[line.sku], line.qty)
            for order in ctx.master.orders.values() for line in order.lines if line.id in lines
        )
        assert ordered <= 1.0 + 1e-9 or len(lines) == 1
    # Split, not only never over: orders whose cases come to more than a pallet are on two or more.
    assert sum(len(lpns) > 1 for lpns in pallets_of_order.values()) >= 5
    # And shared: lines that fit one pallet together ride it, they do not each take their own.
    assert sum(len({e["refs"]["orderLineId"] for e in picks}) > 1 for picks in by_pallet.values()) >= 5


def test_a_full_pallet_line_moves_one_pallet_at_a_time(mixed_run):
    ctx, events = mixed_run
    skus = ctx.master.skus
    pulls = [e for e in events if e["type"] == "PICK_CONFIRM" and e["payload"].get("pickType") == "PALLET"]
    assert pulls
    by_line = defaultdict(list)
    for e in pulls:
        assert 0 < e["payload"]["qty"] <= pallet.pallet_units(skus[e["refs"]["sku"]])
        by_line[e["refs"]["orderLineId"]].append(e)
    assert len({e["refs"]["lpn"] for e in pulls}) == len(pulls), "one pallet, one load"
    assert len({e["refs"]["taskId"] for e in pulls}) == len(pulls)
    lines = {line.id: line for order in ctx.master.orders.values() for line in order.lines}
    two = [line_id for line_id, parts in by_line.items() if len(parts) > 1]
    assert two, "the day should order some line of two pallets"
    out_of_turn = 0
    for line_id, parts in by_line.items():
        assert sum(e["payload"]["qty"] for e in parts) <= lines[line_id].qty
        assert len(parts) <= -(-lines[line_id].qty // pallet.pallet_units(skus[lines[line_id].sku]))
        # Every pull but the last to confirm is a part, so the line is counted picked once.
        parts.sort(key=lambda e: e["ts"])
        assert [e["payload"].get("part", False) for e in parts] == [True] * (len(parts) - 1) + [False]
        # A pull's task ends in its number among the line's pulls; the first has none.
        sent = [int(e["refs"]["taskId"][len(f"PLP-{line_id}."):] or 0) for e in parts]
        out_of_turn += sent != sorted(sent)
    # The last to confirm, not the last sent: on this day a line's second pull confirms first.
    assert out_of_turn, "the day should confirm some line's pulls out of the order they were sent"
    # A line of two pallets that found stock for one: its only pull closes it.
    short = [
        line_id for line_id, parts in by_line.items()
        if len(parts) == 1 and lines[line_id].qty > pallet.pallet_units(skus[lines[line_id].sku])
    ]
    assert short, "the day should leave some line of two pallets with one pull"
    assert all("part" not in by_line[line_id][0]["payload"] for line_id in short)


def test_the_default_day_counts_each_order_line_picked_once(mixed_run):
    ctx, events = mixed_run
    closing = [e["refs"]["orderLineId"] for e in events if e["type"] == "PICK_CONFIRM" and e["payload"].get("part") is not True]
    assert len(closing) == len(set(closing))
    assert set(closing) <= {line.id for order in ctx.master.orders.values() for line in order.lines}
