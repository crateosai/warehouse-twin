"""The robot pick module a site profile can declare: how a robot zone is racked."""

from collections import Counter, defaultdict

import numpy as np
import pytest

import demand as demand_mod
import facility
import slotting


@pytest.fixture(scope="module")
def module():
    facility.use_profile("amr")
    try:
        yield facility.build_facility()
    finally:
        facility.use_profile("standard")


def _module_sides(fac):
    """Every location on a module block, by (block, side)."""
    lo, hi = facility.AMR_MODULE["blocks"]
    sides = defaultdict(list)
    for loc in fac.locations.values():
        if loc.aisle is not None and lo <= loc.aisle <= hi:
            side = "E" if loc.pos[0] > facility.rack_block_x(loc.aisle) else "W"
            sides[(loc.aisle, side)].append(loc)
    return sides


def test_every_block_is_pick_on_one_side_and_reserve_on_the_other(module):
    sides = _module_sides(module)
    lo, hi = facility.AMR_MODULE["blocks"]
    for aisle in range(lo, hi + 1):
        kinds = {side: {loc.type for loc in sides[(aisle, side)]} for side in "WE"}
        assert set(map(frozenset, kinds.values())) == {frozenset({"EACH_PICK"}), frozenset({"RACK_RESERVE"})}
    # So an aisle is picked from both sides or reserve on both sides, never one of each.
    for walkway in range(lo, hi + 2):
        facing = [sides.get((walkway - 1, "E")), sides.get((walkway, "W"))]
        types = {loc.type for side in facing if side for loc in side}
        assert len(types) == 1, (walkway, types)


def test_nothing_is_stored_over_a_pick_bay(module):
    bays = defaultdict(list)
    for (aisle, side), locs in _module_sides(module).items():
        for loc in locs:
            bays[(round(loc.pos[0], 2), round(loc.pos[2], 2))].append(loc)
    picks = [locs for locs in bays.values() if any(l.type == "EACH_PICK" for l in locs)]
    assert picks
    m = facility.AMR_MODULE
    for locs in picks:
        assert all(l.type == "EACH_PICK" and l.level == 0 and l.pos[1] < 2.1 for l in locs)
        assert len(locs) == m["levels"] * m["slots"]


def test_the_apron_and_cross_aisles_are_open_and_routed(module):
    openings = facility._amr_layout_json()["amrModule"]["openings"]
    assert len(openings) == facility.AMR_MODULE["sections"]
    for loc in module.locations.values():
        if loc.type in ("AMR_STATION", "AMR_STATION_STAND", "AMR_QUEUE"):
            continue  # the stations and their queues stand in the apron by design
        x, _, z = loc.pos
        assert not any(x0 < x < x1 and z0 < z < z1 for x0, x1, z0, z1 in openings), loc.id
    x0, x1, _, _ = facility.amr_extent()
    crossing = [s for s in module.graph.segments() if s.axis == "x" and s.lo <= x0 + 1e-6 and s.hi >= x1 - 1e-6]
    for z in facility.amr_cross_zs():
        assert any(abs(s.fixed - z) < 1e-6 for s in crossing), z


def test_nine_equal_zones(module):
    sections, _ = facility.amr_sections()
    walkways = facility.amr_pick_walkways()
    assert len(sections) * len(walkways) == 9
    assert len({len(faces) for faces in sections}) == 1


def test_a_bays_fastest_skus_have_reserve_right_behind_them(module):
    rng = np.random.default_rng(7)
    master = demand_mod.build_master(rng, module, sku_count=2400, order_count=50, asn_count=1)
    slots = [s for s in master.slots.values() if "-S" in s.face_id]
    assert len(slots) == sum(1 for l in module.locations.values() if l.type == "EACH_PICK")
    behind = 0
    for slot in slots:
        bay = slot.face_id.rpartition("-S")[0]
        other = "E" if bay[3] == "W" else "W"
        for rid in slot.reserve_ids:
            assert master.inventory.get(master.inv_key(rid, slot.sku), 0) > 0
            behind += rid.startswith(f"{bay[:3]}{other}{bay[4:]}-L")
    assert behind == 4 * len(slots) // (facility.AMR_MODULE["levels"] * facility.AMR_MODULE["slots"])
    fast = [s for s in slots if master.skus[s.sku].velocity == "A"]
    assert fast and all(s.reserve_ids for s in fast)


def test_zone_balanced_slotting_deals_the_fast_movers_out_evenly(module):
    faces = [l for l in module.locations.values() if l.type == "EACH_PICK"]
    zones = facility.amr_zone_count()
    bays = {facility.amr_bay(f.id) for f in faces}

    def first(policy: str, n: int) -> list:
        return slotting.strategy(policy).order(faces)[:n]

    balanced = Counter(facility.amr_zone_of(f) for f in first("zone_balanced", 20 * zones))
    assert sorted(balanced) == list(range(zones)) and set(balanced.values()) == {20}
    assert {facility.amr_bay(f.id) for f in first("zone_balanced", len(bays))} == bays
    # What it fixes: golden-zone slotting puts the same fast movers in the front zones only.
    assert len({facility.amr_zone_of(f) for f in first("velocity", 20 * zones)}) < zones


def test_the_belt_turns_only_where_it_runs_level(module):
    """A belt cannot turn on a slope. Each turn is a flat square a belt's width across, so the
    runs either side of it are level at its height and at least half a width long."""
    path = facility.amr_belt_path()
    half = facility.AMR_BELT_W / 2
    for a, b in zip(path, path[1:]):
        assert (a[0] != b[0]) != (a[1] != b[1]), f"the run from {a} to {b} lies along neither x nor z"
    axis = [0 if a[0] != b[0] else 1 for a, b in zip(path, path[1:])]
    turns = [i for i in range(1, len(path) - 1) if axis[i - 1] != axis[i]]
    assert len(turns) >= 2, "the belt turns over the main aisle and again onto the sorter"
    for i in turns:
        for a, b in ((path[i - 1], path[i]), (path[i], path[i + 1])):
            assert a[2] == b[2] == path[i][2], f"the belt turns at {path[i]} on a slope"
            assert abs(b[0] - a[0]) + abs(b[1] - a[1]) >= half - 1e-9


def test_the_sort_area_stands_in_front_of_the_robot_zone_only(module):
    """The robot module's sort and build area closes the front of house only in front of the
    module itself, where the pack bay it replaces already did. From every storage aisle outside
    the module, and from the module's own outer aisles that trucks use, a truck still drives
    straight down from the main aisle to the dock."""
    x0, x1, _, _ = facility.amr_extent()
    segments = module.graph.segments_json()

    def straight_down(x: float) -> bool:
        return any(
            s["axis"] == "z" and abs(s["fixed"] - x) < 1e-6
            and s["lo"] <= facility.DOCK_CORRIDOR_Z + 1e-6 and s["hi"] >= facility.MID_CORRIDOR_Z - 1e-6
            for s in segments
        )

    outside = [x for x in facility.travel_aisle_xs() if x <= x0 + 1e-6 or x >= x1 - 1e-6]
    assert len(outside) > 10
    assert [x for x in outside if not straight_down(x)] == []
    west, east = facility.amr_sort_band_xs()
    assert x0 < west and east < x1


def test_the_standard_building_has_no_module():
    facility.use_profile("standard")
    assert facility.AMR_MODULE is None and facility.RESERVE_AISLES == ()
    assert "amrModule" not in facility.layout_json()


@pytest.mark.parametrize("module_spec", [
    {"fromAisle": 8, "toAisle": 12},                 # an odd number of blocks
    {"fromAisle": 8, "toAisle": 13, "sections": 4},  # 14 bays a side do not split into 4
    {"fromAisle": 8, "toAisle": 13, "pickLevels": 7},
    {"fromAisle": 8, "toAisle": 13, "sortLanes": 6},  # a sort area wider than the module
])
def test_a_module_that_cannot_be_racked_is_refused(module_spec):
    try:
        with pytest.raises(facility.LayoutError):
            facility.use_profile({"name": "probe", "amrModule": module_spec})
    finally:
        facility.use_profile("standard")
