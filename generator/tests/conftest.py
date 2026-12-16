"""Shared fixtures. The generator modules import each other flat, so tests add the
generator directory to the path the same way generate.py's callers do."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pytest

import config as config_mod
import demand as demand_mod
import facility as fac_mod
import generate as gen
import writer as writer_mod
import flows.equipment as equipment_flow
from events import EventLog
from sim import SimContext, build_pool, default_start_positions


@pytest.fixture(autouse=True)
def default_config():
    """Every test starts from the default configuration and cannot leak an overlay."""
    config_mod.set_active(config_mod.SimulationConfig())
    yield
    config_mod.set_active(config_mod.SimulationConfig())


@pytest.fixture()
def rng():
    return np.random.default_rng(7)


@pytest.fixture(scope="session")
def built_facility():
    import facility

    return facility.build_facility()


@pytest.fixture(scope="session")
def small_run():
    """One full small day, built once and shared. The generator's own end-to-end output,
    so tests assert against the thing that ships rather than a hand-built fixture."""
    config_mod.set_active(config_mod.SimulationConfig())
    rng = np.random.default_rng(11)
    fac = fac_mod.build_facility()
    master = demand_mod.build_master(rng, fac, sku_count=200, order_count=150, asn_count=3)
    log = EventLog()
    bays = equipment_flow.assign_bays(fac, master)
    pool = build_pool(master, fac, default_start_positions(master, fac, bays), demand_mod.WINDOW_START)
    ctx = SimContext(fac=fac, master=master, log=log, rng=rng, pool=pool, inv=dict(master.inventory))
    ctx.charge_bays = bays
    gen.run_simulation(ctx, routing="serpentine", say=lambda *a, **k: None)
    events = log.sorted_events()
    handling = log.sorted_handling()
    meta = writer_mod.meta_json(
        layout=fac_mod.layout_with_graph(fac),
        seed=11, routing_strategy="serpentine", generated_at="test",
        counts={"events": len(events), "orders": len(master.orders),
                "orderLines": sum(len(o.lines) for o in master.orders.values()),
                "handlingTasks": len(handling), "skus": len(master.skus),
                "locations": len(fac.locations)},
    )
    return ctx, meta, writer_mod.master_json(fac, master), events, handling
