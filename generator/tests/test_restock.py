"""Replenishment in layers (`flows/restock.py`): what a pick slot asks for, and a small store
day that has to end.

A SKU bought by the case keeps its stock in its slot, and the slot's minimum is the SKU's
reorder point. Where that point is more than the largest shelf slot holds, the minimum is the
slot's capacity and the rest of the stock stands in reserve: the slot is at its minimum when
it is full.
"""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import simpy

import config as config_mod
import demand as demand_mod
import facility as fac_mod
import generate as gen
from events import EventLog
from flows import restock
from sim import Pool, SimContext, Worker

GENERATE = Path(__file__).resolve().parents[1] / "generate.py"

#: Ten stores ordering from twenty items, released, restocked, slotted and put away as the cart
#: study is (studies/asrs-before.json and its scenario), with a small crew, the default
#: handling times and no shifts or labour standards. So few items sell enough each that, at
#: the study's three days of safety stock, some SKUs bought by the case open with their slot
#: full, its minimum at its capacity, and stock in reserve (`_full_at_their_minimum` counts
#: them).
SMALL_STORE_DAY = {
    "world": {
        "profile": "cart", "orders": 10, "skus": 20,
        "demand": {"book": "store", "routes": 1, "departures_per_route": 1, "cycle_stock": True, "safety_days": 3.0},
    },
    "policy": {
        "waves": {"release": "truck", "standard_lines_per_hour": 81.0, "release_when_stocked": True},
        "restock": {"layered": True},
        "roster": {
            "order_pickers": 0, "case_pickers": 0, "bulk_forklifts": 0, "packers": 0,
            "cart_pickers": 4, "replen_trucks": 2, "palletizers": 1,
        },
        "slotting": "zone_balanced", "replenish_to": "capacity", "putaway_to": "free",
        "cart": {"carts_per_bay": 2},
    },
}


def _replenisher(*, capacity: int, minimum: int, on_hand: int, reserve: int) -> restock.Replenisher:
    """The controller over one slot and the reserve position behind it. Its one reach truck is
    out on a task, so a need raised waits where the test can see it."""
    slot = demand_mod.Slot(
        face_id="SLOT", face_type="EACH_PICK", sku="SKU", aisle=4, z=0.0,
        capacity=capacity, replen_min=minimum, reserve_ids=["RESERVE"],
    )
    master = demand_mod.MasterData(
        skus={}, carriers=[], resources={}, orders={}, loads={}, trailers={}, asns={},
        slots={slot.face_id: slot}, slot_of_sku={slot.sku: slot},
    )
    truck = Worker(id="RT-01", role="REPLEN", equipment="REACH_TRUCK", max_level=5, at="RESERVE", free_at=0)
    ctx = SimContext(
        fac=None, master=master, log=EventLog(), rng=None, pool=Pool({truck.id: truck}, None),
        inv={"SLOT|SKU": on_hand, "RESERVE|SKU": reserve},
    )
    ctx.env = simpy.Environment()
    return restock.Replenisher(ctx)


def _full_at_their_minimum(config_path: Path, seed: int) -> int:
    """The pick slots of a day that open full, with their minimum at their capacity and stock
    in reserve: the day's building and book as `generate.py` draws them, with no simulation."""
    cfg = gen.build_config(gen.parse_args(["--seed", str(seed), "--config", str(config_path)]))
    config_mod.set_active(cfg)
    try:
        fac_mod.use_profile(cfg.world.profile)
        master = demand_mod.build_master(
            np.random.default_rng(cfg.world.seed), fac_mod.build_facility(),
            sku_count=cfg.world.skus, order_count=cfg.world.orders, asn_count=cfg.world.inbound_asns,
        )
    finally:
        fac_mod.use_profile("standard")
        config_mod.set_active(config_mod.SimulationConfig())

    def held(loc_id: str, sku: str) -> int:
        return master.inventory.get(master.inv_key(loc_id, sku), 0)

    return sum(
        1 for slot in master.slots.values()
        if slot.replen_min >= slot.capacity
        and held(slot.face_id, slot.sku) >= slot.capacity
        and any(held(rid, slot.sku) > 0 for rid in slot.reserve_ids)
    )


def test_a_full_slot_at_its_minimum_raises_no_need():
    replenisher = _replenisher(capacity=72, minimum=72, on_hand=72, reserve=105)
    replenisher.check("SLOT", "SKU")
    assert replenisher.needs == {}
    # One unit released against it and it is under its capacity: it needs its min, as before.
    replenisher.ctx.allocate("SLOT", "SKU", 1)
    replenisher.check("SLOT", "SKU")
    assert replenisher.needs["SLOT"].trigger == "min"


def test_a_slot_with_room_needs_its_min_at_its_minimum_and_not_above_it():
    replenisher = _replenisher(capacity=72, minimum=18, on_hand=19, reserve=105)
    replenisher.check("SLOT", "SKU")
    assert replenisher.needs == {}
    replenisher.ctx.allocate("SLOT", "SKU", 1)
    replenisher.check("SLOT", "SKU")
    assert replenisher.needs["SLOT"].trigger == "min"


def test_a_day_with_slots_whose_minimum_is_their_capacity_ends_and_loads_its_trucks(tmp_path):
    """Generated as its own process with a time limit, so a day that cannot end fails here and
    does not hold up the suite: a full slot at its minimum once asked again and again for stock
    it had no room for, each task over as it began, and the clock never moved."""
    config = tmp_path / "small-store-day.json"
    config.write_text(json.dumps(SMALL_STORE_DAY))
    assert _full_at_their_minimum(config, 42) > 0, "the small day has no slot that opens full at its minimum"
    out = tmp_path / "day"
    done = subprocess.run(
        [sys.executable, str(GENERATE), "--quiet", "--seed", "42", "--encoding", "identity", "--config", str(config), "--out", str(out)],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    master = json.loads((out / "master.json").read_text())
    events = json.loads((out / "events.json").read_text())
    left = {e["payload"].get("truckId") for e in events if e["type"] == "TRUCK_DEPART"}
    aboard = {e["refs"]["orderId"] for e in events if e["type"] == "SHIP_CONFIRM"}
    assert left >= set(master["trucks"])
    assert aboard == set(master["orders"])
