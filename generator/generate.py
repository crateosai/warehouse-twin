"""Entry point — build one dataset bundle.

    python generate.py --seed 42 --out ../app/public/dataset

Two passes: master + demand, then the operational model. One
``numpy.random.Generator`` is threaded through both and there are no wall-clock calls, so
the same seed produces the same bundle byte for byte.

The run ends at the validation gate. If any invariant fails the bundle is not written —
a demo that replays inconsistent data is worse than no demo.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np
import simpy

import demand as demand_mod
import config
import disruptions as disruptions_mod
import picking as picking_mod
import slotting as slotting_mod
import facility as fac_mod
import routing as routing_mod
import shifts as shifts_mod
import standards as standards_mod
import standards_file as standards_file_mod
import traffic as traffic_mod
import validate as validate_mod
import writer as writer_mod
from events import EventLog
from flows import amr as amr_flow
from flows import asrs as asrs_flow
from flows import cartpick as cart_flow
from flows import equipment as equipment_flow
from flows import inbound as inbound_flow
from flows import outbound as outbound_flow
from flows import release as release_flow
from flows import restock as restock_flow
from flows import trucks as trucks_flow
from flows import yard as yard_flow
from routing import strategy as routing_strategy
from sim import SimContext, build_pool, check_can_close, default_start_positions, footprint_of

#: Waves release on this cadence.
def WAVE_INTERVAL_MS() -> int:
    return int(config.active().policy.waves.interval_minutes * 60_000)


def WAVE_FIRST_OFFSET_MS() -> int:
    return int(config.active().policy.waves.first_offset_minutes * 60_000)
#: Releases stop this many hours into the window.
#:
#: A DC stops releasing well before its carrier cutoffs and works the backlog down. If the
#: last wave released near the end of the day its picking, packing and loading would all
#: happen after the scrubber ran out, and the replay would end with a floor full of
#: freight that never ships. The rest of the day is fulfilment, not release.
def WAVE_LAST_RELEASE_HOURS() -> float:
    """Waves run until just past the order cutoff, so every order joins a wave at or
    after its own release."""
    return config.active().policy.waves.last_release_hours


#: The one place a generated bundle belongs: the app's public directory.
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "app/public/dataset"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate a Digital Twin dataset bundle.")
    # World flags default to None so a config or scenario file is not clobbered by an
    # argparse default nobody typed. An unsupplied flag means "whatever the config says".
    p.add_argument("--seed", type=int, default=None)
    # Anchored to this file, not the caller's cwd. The bundle has exactly one home in the
    # repo, so a default that moves with the shell's working directory can only ever be
    # wrong — and it fails silently, writing a complete bundle somewhere nothing reads.
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument(
        "--config",
        type=Path,
        default=None,
        help="JSON overlay onto the whole SimulationConfig, world included",
    )
    p.add_argument(
        "--scenario",
        type=Path,
        default=None,
        help=(
            "a named policy overlay plus disruptions, applied to the config's world. "
            "Cannot change the world — that is what makes two runs comparable."
        ),
    )
    p.add_argument("--orders", type=int, default=None)
    p.add_argument("--profile", default=None, help="site profile the building is composed from")
    p.add_argument("--skus", type=int, default=None)
    p.add_argument("--asns", type=int, default=None)
    p.add_argument(
        "--routing",
        default=None,
        help=f"pick sequencing strategy: {', '.join(sorted(routing_mod.STRATEGIES))}",
    )
    p.add_argument(
        "--slotting",
        default=None,
        help=f"slotting policy: {', '.join(sorted(slotting_mod.STRATEGIES))}",
    )
    p.add_argument(
        "--picking",
        default=None,
        help="pick methodology: discrete, batch or cluster",
    )
    p.add_argument(
        "--encoding",
        choices=("gzip", "identity"),
        default="gzip",
        help="how master/events/handling are written; meta.json always stays plain",
    )
    p.add_argument(
        "--fitted",
        type=Path,
        default=None,
        help="service-time ranges fitted from a ledger (meta.fitted shape); read before the config's times",
    )
    p.add_argument(
        "--standards",
        default=None,
        help=(
            "labour standards file the policy's standards and handling times start from: a name in "
            "generator/labor-standards, or a path. Overrides the config's standards_file."
        ),
    )
    p.add_argument("--quiet", action="store_true")
    return p.parse_args(argv)


def build_config(args: argparse.Namespace) -> config.SimulationConfig:
    """Config file, then scenario, then explicit CLI flags — in that order.

    A scenario is applied *onto the config's world and policy* rather than onto a fresh default, so
    ``--config a-busier-day.json --scenario batch-picking.json`` compares the batch policy
    against that busier day rather than silently against the standard one. ``--standards``
    is the one flag that goes under them: it names the labour standards file the config's
    policy starts from.
    """
    cfg = config.load_config(args.config, standards=args.standards)
    if args.scenario is not None:
        cfg = config.load_scenario(args.scenario, baseline=cfg)

    world = dataclasses.replace(
        cfg.world,
        **{
            field: value
            for field, value in (
                ("seed", args.seed),
                ("orders", args.orders),
                ("skus", args.skus),
                ("inbound_asns", args.asns),
                ("profile", args.profile),
            )
            if value is not None
        },
    )
    policy = dataclasses.replace(
        cfg.policy,
        **{
            field: value
            for field, value in (("routing", args.routing), ("slotting", args.slotting))
            if value is not None
        },
    )
    if args.picking is not None:
        policy = dataclasses.replace(
            policy, picking=dataclasses.replace(policy.picking, method=args.picking)
        )

    # Fail on an unknown strategy name here, at the boundary, rather than part-way through
    # a two-minute generation run.
    routing_mod.strategy(policy.routing)
    slotting_mod.strategy(policy.slotting)
    if policy.picking.method not in picking_mod.METHODS:
        known = ", ".join(sorted(picking_mod.METHODS))
        raise SystemExit(f"unknown pick methodology '{policy.picking.method}' (known: {known})")

    return dataclasses.replace(cfg, world=world, policy=policy)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started = time.time()

    def say(msg: str) -> None:
        if not args.quiet:
            print(msg, flush=True)

    fitted = None
    cfg = build_config(args)
    if args.fitted is not None:
        # Fitted before assumed: a range the ledger supports replaces the one the
        # config guessed, and meta says which was used. Only the parameters the fit names.
        fitted = json.loads(args.fitted.read_text())
        times = {param: entry["value"] for param, entry in fitted.items() if param in {f.name for f in dataclasses.fields(cfg.policy.times)}}
        cfg = dataclasses.replace(cfg, policy=dataclasses.replace(cfg.policy, times=config.overlay_times(cfg.policy.times, times)))
        cfg = config.with_explicit_times(cfg, times)
    config.set_active(cfg)
    rng = np.random.default_rng(cfg.world.seed)

    scenario = "" if cfg.name == "baseline" else f" · scenario {cfg.name}"
    say(f"pass 1 · facility + demand (seed {cfg.world.seed}){scenario}")
    fac_mod.use_profile(cfg.world.profile)
    fac = fac_mod.build_facility()
    if cfg.standards_file is not None:
        # A run on a labour standards file: the handling times no one set are the elements'
        # normal times over this building's dock run. Nothing has read policy.times yet: the
        # building reads the roster and the cart rule only.
        cfg = standards_file_mod.derive_times(cfg, fac)
        config.set_active(cfg)
        say(f"labour standards {cfg.standards_file.name} ({cfg.standards_file.digest}) · {len(cfg.standards_file.derived)} handling times from the elements")
    master = demand_mod.build_master(
        rng,
        fac,
        sku_count=cfg.world.skus,
        order_count=cfg.world.orders,
        asn_count=cfg.world.inbound_asns,
    )

    log = EventLog()
    # Bays are assigned before the pool exists, because a shift starts with the powered
    # equipment on charge rather than scattered over the pick faces.
    charge_bays = equipment_flow.assign_bays(fac, master)
    start_at = default_start_positions(master, fac, charge_bays)
    pool = build_pool(master, fac, start_at, demand_mod.WINDOW_START)
    ctx = SimContext(
        fac=fac,
        master=master,
        log=log,
        rng=rng,
        seed=cfg.world.seed,
        pool=pool,
        inv=dict(master.inventory),
    )
    # The equipment flow's charge bays; its idle process parks units in them.
    ctx.charge_bays = charge_bays
    # An idle unit in the way of a move being planned is asked to drive off (phase 7).
    ctx.clear = lambda worker_id: equipment_flow.clear(ctx, worker_id)
    # Disruptions resolve against the clock, so they are wired as state rather than baked
    # into the roster or the door map. Without any configured, every lookup answers
    # "available" and the generator behaves exactly as it did before they existed.
    ctx.disruptions = disruptions_mod.Disruptions.from_config()
    pool.disruptions = ctx.disruptions
    ctx.disruptions.emit(log)
    if cfg.policy.shifts.on:
        # Shifts (the shuttle study's new day): each person's hours and gaps are asked as an
        # absence is, and idle people may take other roles' work.
        ctx.shifts = shifts_mod.Shifts(master, {w: pool.worker(w) for w in pool.ids()}, cfg.policy.shifts, cfg.policy.roster)
        ctx.disruptions.shifts = pool.shifts = ctx.shifts
        # Spare pallet jacks stand on the dock bank's bays no one on the roster is given.
        _, dock = equipment_flow.bays(fac)
        ctx.shifts.spares = {bay: None for bay in dock if bay not in set(charge_bays.values())}

    say("pass 2 · operational model")
    run_simulation(ctx, routing=cfg.policy.routing, say=say)

    events = log.sorted_events()
    handling = log.sorted_handling()

    counts = {
        "events": len(events),
        "orders": len(master.orders),
        "orderLines": sum(len(o.lines) for o in master.orders.values()),
        "handlingTasks": len(handling),
        "skus": len(master.skus),
        "locations": len(fac.locations),
    }

    meta = writer_mod.meta_json(
        layout=fac_mod.layout_with_graph(fac),
        seed=cfg.world.seed,
        routing_strategy=cfg.policy.routing,
        # Derived from the seed, never the wall clock: determinism is the contract.
        generated_at=f"seed-{cfg.world.seed}-v{writer_mod.BUNDLE_VERSION}",
        counts=counts,
        encoding=args.encoding,
        fitted=fitted,
        book=master.book,
        stock_check=restock_flow.stock_check(ctx) if cfg.world.demand.cycle_stock else None,
        shifts=ctx.shifts.export() if ctx.shifts is not None else None,
        standards=std.to_json() if (std := standards_mod.of(ctx)) is not None else None,
        standards_file=cfg.standards_file.to_json() if cfg.standards_file is not None else None,
        window_end=writer_mod.records_end(events, handling) if cfg.policy.shifts.on else None,
    )
    master_payload = writer_mod.master_json(fac, master)

    say("validating invariants")
    problems = validate_mod.validate_bundle(
        meta=meta, master=master_payload, events=events, handling=handling
    )
    # The shuttle system's kept count of free front positions, which every store and set-aside
    # rests on, held to the positions themselves as the day ends.
    if (system := getattr(master, "asrs_system", None)) is not None:
        problems += system.room_problems()
    if problems:
        print(f"\nBUNDLE REJECTED — {len(problems)} invariant failure(s):", file=sys.stderr)
        for problem in problems[: validate_mod.MAX_REPORTED]:
            print(f"  • {problem}", file=sys.stderr)
        if len(problems) > validate_mod.MAX_REPORTED:
            print(f"  … and {len(problems) - validate_mod.MAX_REPORTED} more", file=sys.stderr)
        return 1
    # Not refusals: the day adds up and fell short of something. Printed when quiet too, since
    # a study generates its days quietly and averages in what it is not told about.
    for warning in validate_mod.warnings(master=master_payload, events=events):
        print(f"WARNING: {warning}", file=sys.stderr)
    # The shuttle system's own count of where its set-aside reserve gave way, which the log
    # cannot show: the controller's reason for a position is not in the feed.
    if (system := getattr(master, "asrs_system", None)) is not None:
        for warning in system.warnings():
            print(f"WARNING: {warning}", file=sys.stderr)

    out_dir = args.out.resolve()
    sizes = writer_mod.write_bundle(
        out_dir,
        meta=meta,
        master=master_payload,
        events=events,
        handling=handling,
        encoding=args.encoding,
    )

    say("")
    say(f"wrote {out_dir}")
    shipped = 0
    for name in ("meta.json", "master.json", "events.json", "handling.json"):
        on_disk = sizes.get(f"{name}.gz", sizes.get(name, 0))
        raw = sizes.get(f"{name}.raw")
        suffix = ".gz" if f"{name}.gz" in sizes else ""
        line = f"  {name + suffix:19s} {writer_mod.human_size(on_disk):>9s}"
        if raw:
            line += f"   (from {writer_mod.human_size(raw)} json)"
        say(line)
        shipped += on_disk
    say(f"  {'shipped total':19s} {writer_mod.human_size(shipped):>9s}")
    say("")
    say(
        f"{counts['events']:,} events · {counts['orders']:,} orders · "
        f"{counts['orderLines']:,} lines · {counts['handlingTasks']:,} handling rows"
    )
    say(
        f"layout {meta['layoutHash']} · routing {cfg.policy.routing}"
        f" · slotting {cfg.policy.slotting} · picking {cfg.policy.picking.method}"
        f" · {time.time() - started:.1f}s"
    )
    return 0


def run_simulation(ctx: SimContext, *, routing: str, say) -> None:
    """Advance the sim clock over the window, releasing waves and running trucks.

    Jobs run in chronological order, not in whatever order is convenient to write. That
    matters because resources are assigned from a shared pool: planning a 13:00 wave
    before an 07:00 trailer would hand the same receiver to both and leave an actor
    apparently in two places when the log is replayed by timestamp.
    """
    strategy = routing_strategy(routing)
    stations = outbound_flow.build_pack_stations(ctx)
    # Every stacking level of every footprint, cycled in order. Two unit loads on the floor
    # at the same time land on different positions because the pool is far larger than
    # peak occupancy — freight that overlaps in space is freight the viewer cannot count.
    # Staging lanes grouped by carrier, in front of that carrier's own doors.
    yard = outbound_flow.StageYard(ctx)
    # Powered units plan around the existing space-time reservations.
    ctx.planner = traffic_mod.Traffic(ctx.fac.graph.floor_adjacency, routing_mod.LANE_OFFSET())
    ctx.planner.on_leave = ctx._on_leave
    # Every powered unit is standing somewhere before its first task: hold that ground too.
    for worker_id in sorted(ctx.pool.ids()):
        worker = ctx.pool.worker(worker_id)
        fp = footprint_of(worker)
        if fp is not None:
            ctx.planner.stand(worker.id, ctx.fac.graph.node_of(worker.at), 0.0, fp, demand_mod.WINDOW_START)
    staged: list = []

    # A day released by truck has no clock: each truck is its own wave (`flows/release.py`).
    by_truck = config.active().policy.waves.release == "truck"
    waves = [] if by_truck else _wave_schedule(ctx)
    inbound_jobs = [
        (ctx.master.asns[asn_id].appointment, "inbound", asn_id)
        for asn_id in sorted(ctx.master.asns)
    ]
    wave_jobs = [(ts, "wave", (wave_id, orders)) for wave_id, ts, orders in waves]

    in_doors = sorted(loc.id for loc in ctx.fac.locations.values() if loc.type == "DOCK_IN")

    # One clock. Every flow is a process on it; the job loop only starts the
    # inbound trailers and offers staged freight to dispatch at each job's instant.
    ctx.env = simpy.Environment(initial_time=demand_mod.WINDOW_START)
    if ctx.shifts is not None:
        # Posts are shared out again as each shift starts and ends (`Shifts.fits_post`).
        for at in ctx.shifts.boundaries():
            ctx.env.timeout(max(0, at - demand_mod.WINDOW_START)).callbacks.append(lambda _: ctx.pool.reoffer_all(ctx.env))
    # The yard's road, doors and bays as resources (phase 6).
    site = yard_flow.Site(ctx)
    if ctx.master.trucks:
        # A day with store routes: trucks leave on their schedule, and the building keeps
        # count of each (the shuttle study's new day).
        ctx.trucks = trucks_flow.Trucks(ctx.master)
        dispatcher = trucks_flow.ScheduledDispatcher(ctx, yard, site)
    else:
        dispatcher = OutboundDispatcher(ctx, yard, site)
    # The pack and pallet lines are processes on that clock (phase 4): a tote joins its
    # bench's queue when it is set down, a pallet closes when it is full or due.
    palletize_line = outbound_flow.PalletizeLine(ctx, yard, staged, on_staged=dispatcher.offer)
    pack_line = outbound_flow.PackLine(ctx, stations, palletize_line)
    if by_truck:
        ctx.release = release_flow.TruckRelease(
            ctx,
            yard=yard,
            release=lambda orders, wave_id, at, face_ready, extra: outbound_flow.release_now(
                ctx, wave_id=wave_id, ts=at, orders=orders, face_ready=face_ready, stations=stations, yard=yard,
                staged=staged, pack_line=pack_line, strategy=strategy, extra=extra,
            ),
            plan_replen=lambda orders, wave_id, hot: outbound_flow._plan_replenishment(ctx, wave_id=wave_id, orders=orders, hot=hot),
            idle=lambda: (
                cart_flow.idle(ctx) if cart_flow.on() else amr_flow.idle(ctx) if amr_flow.robots_on() else asrs_flow.idle(ctx)
            ),
        )
    if config.active().policy.restock.layered and not asrs_flow.on():
        # Pick faces replenished in layers (the shuttle study's new day): the controller takes
        # the faces' needs and gives them to the reach trucks, the most urgent first, and an
        # idle truck tops a face off. A shuttle module is replenished at decant instead.
        ctx.restock = restock_flow.Replenisher(ctx)
        ctx.on_idle = ctx.restock.idle
        ctx.env.process(ctx.restock.poll())
    if asrs_flow.on():
        # A shuttle module stands on the same clock: its stations and decant. A
        # day released by truck releases each truck once.
        asrs_flow.start(ctx, pack_line, waves=len(ctx.master.trucks) if by_truck else len(waves))
    jobs = sorted(inbound_jobs + wave_jobs, key=lambda j: (j[0], j[1]))
    # Every unit is a process: it takes queued tasks as it frees and parks when idle,
    # rather than being booked ahead by whoever needs it next.
    for worker_id in sorted(ctx.pool.ids()):
        ctx.env.process(equipment_flow.unit(ctx, ctx.pool.worker(worker_id)))
    if ctx.release is not None:
        # The runs on their schedule, which the day's drain waits for, and the pull forward.
        ctx.tasks.append(ctx.env.process(ctx.release.scheduled()))
        ctx.env.process(ctx.release.poll())

    # Each wave is a process (phase 3): it queues its replenishment ahead of release on its
    # own clock, then releases its tours at the wave's time.
    for job_ts, kind, payload in jobs:
        if kind == "wave":
            wave_id, orders = payload
            ctx.tasks.append(ctx.env.process(
                outbound_flow.release_wave(
                    ctx,
                    wave_id=wave_id,
                    ts=job_ts,
                    orders=orders,
                    stations=stations,
                    yard=yard,
                    staged=staged,
                    pack_line=pack_line,
                    strategy=strategy,
                )
            ))

    def day(env: simpy.Environment):
        for job_ts, kind, payload in jobs:
            yield env.timeout(max(0, job_ts - env.now))
            # One clock for everything. Pack, palletizing and dispatch advance to this job's
            # instant before it runs, so every shared resource — doors, yard bays, staging
            # lanes — sees demand in sim order. Running them as phases after the waves meant
            # half the day was generated with time rewound, and the scalar resource maps
            # turned generation order into hours of phantom queueing at empty doors.
            if kind == "inbound":
                asn = ctx.master.asns[payload]
                ctx.tasks.append(env.process(yard_flow.visit(
                    ctx,
                    site,
                    trailer=ctx.master.trailers[asn.trailer_id],
                    door_id=asn.door_id,
                    doors=in_doors,
                    work=lambda docked_at, asn=asn: inbound_flow.unload_and_putaway(
                        ctx, asn=asn, door_id=asn.door_id, docked_at=docked_at
                    ),
                    settle_ms=120_000,
                )))

        # Drain: everything still in flight completes on the same clock, unbounded — every
        # task, tote, open pallet and trailer, including the work they start while draining.
        # What is still staged when nothing else is moving sails on partial trailers.
        # Work first; then no more freight can be staged, so open trailers load what is
        # left and leave, and a carrier with freight but no trailer gets one.
        while True:
            pending = [p for p in ctx.tasks if not p.triggered]
            if pending:
                yield env.all_of(pending)
                continue
            dispatcher.offer(staged)
            if not dispatcher.closing:
                dispatcher.close()
            trailers = [p for p in dispatcher.trailers if not p.triggered]
            if trailers:
                yield env.all_of(trailers)
                continue
            if any(dispatcher.pending.values()):
                continue
            break
        dispatcher.closed = True

        if ctx.release is not None:
            plan = ctx.release.plan
            say(
                f"  {len(plan)} trucks released, {sum(p.pulled for p in plan)} pulled forward · next truck held for "
                f"its lane {ctx.release.held['lane']} times, for staging {ctx.release.held['staging']}, for stock {ctx.release.held['stock']} · "
                f"{len(inbound_jobs)} inbound trailers"
            )
        else:
            say(f"  {len(waves)} waves released · {len(inbound_jobs)} inbound trailers")
        # Planned against unplanned, by reason: a move the planner could not place is timed
        # alone and can still collide, so the count belongs next to the collision count.
        t = ctx.planner.table
        say(f"  traffic · {ctx.planner.planned} moves planned · unplanned {dict(t.unplanned) or 0} · {t.overlapped_starts} started overlapped · {t.expansions:,} states searched")
        if yard.forced_shares:
            # Capacity pressure is a number, not a silent overlap — if the bands are too
            # small for the dwell, say so where it is seen.
            say(f"  WARNING: staging bands over capacity {yard.forced_shares} times")
        if config.active().world.demand.cycle_stock:
            say(restock_flow.summary(ctx))
        if ctx.trucks is not None:
            lanes = {id(end): end.by_truck for _, _, end in getattr(ctx, "_amr_lanes", {}).get("of", {}).values()}.values()
            say(
                f"  trucks · {len(ctx.trucks.gone)} of {len(ctx.master.trucks)} left complete "
                f"{sum(1 for t in ctx.master.trucks if ctx.trucks.complete(t))} · "
                f"cartons waited on a sort lane for a pallet spot {sum(l.waits for l in lanes)} times, "
                f"pallets closed to free one {sum(l.forced for l in lanes)}"
            )

    ctx.env.process(day(ctx.env))
    ctx.env.process(dispatcher.run(staged))
    ctx.env.run()


def _wave_schedule(ctx: SimContext) -> list[tuple[str, int, list]]:
    """Assign every order to the first wave released at or after its own release time."""
    starts: list[int] = []
    last_release = demand_mod.WINDOW_START + int(WAVE_LAST_RELEASE_HOURS() * 3_600_000)
    t = demand_mod.WINDOW_START + WAVE_FIRST_OFFSET_MS()
    while t <= last_release:
        starts.append(t)
        t += WAVE_INTERVAL_MS()

    buckets: dict[int, list] = {ts: [] for ts in starts}
    d = config.active().world.demand
    lead_ms = {
        "EXPRESS": d.lead_hours_express,
        "STANDARD": d.lead_hours_standard,
        "ECONOMY": d.lead_hours_economy,
    }

    for order_id in sorted(ctx.master.orders):
        order = ctx.master.orders[order_id]
        released = order.ship_by - int(lead_ms[order.service] * 3_600_000)
        target = next((ts for ts in starts if ts >= released), starts[-1])
        buckets[target].append(order)

    return [
        (f"WAVE-{i + 1:02d}", ts, buckets[ts])
        for i, ts in enumerate(starts)
        if buckets[ts]
    ]


class OutboundDispatcher:
    """Outbound as live loading: a carrier's trailer at its door, loaded as freight is staged.

    When a carrier has freight staged and no trailer open, one is called to one of its doors
    and loaded unit by unit as freight arrives, by one loader who stays with it. The trailer leaves when it is full, when the earliest
    ship-by aboard comes due, when it has held the door long enough, or when the day's work
    is done. A full trailer calls the next one if freight is still waiting.

    This replaces building loads as chunks filled and pre-positioning each trailer 55
    minutes ahead of staging, which depended on knowing when the freight would arrive.
    Without that foresight, a trailer called when its load was complete arrived
    long after the freight: 203 late orders against 29, and freight a median 50 minutes in
    staging.
    """

    def __init__(self, ctx: SimContext, yard, site: yard_flow.Site):
        self.disruptions = ctx.disruptions
        self.ctx = ctx
        self.yard = yard
        self.site = site
        self.doors = sorted(
            loc.id for loc in ctx.fac.locations.values() if loc.type == "DOCK_OUT"
        )
        self.pending: dict[str, list] = {}
        #: Per carrier, the trailer taking freight, if any, and the event that wakes it.
        self._open: dict[str, simpy.Event | None] = {}
        self.index = 0
        #: Set once no more freight can be staged: open trailers finish and leave.
        self.closing = False
        self.closed = False
        #: Trailer processes, which the day's drain waits on separately from the work.
        self.trailers: list[simpy.Process] = []

    def offer(self, staged: list) -> None:
        """Absorb newly staged units; wake each carrier's open trailer, or call one."""
        for unit in staged:
            carrier = self.ctx.master.carrier_of_order[unit.order_id]
            self.pending.setdefault(carrier, []).append(unit)
        staged.clear()
        for carrier in sorted(self.pending):
            if not self.pending[carrier]:
                continue
            if carrier not in self._open:
                self._call(carrier)
            else:
                self._wake(carrier)

    def run(self, staged: list):
        """Absorb freight staged anywhere, every minute, until the day is closed."""
        while not self.closed:
            self.offer(staged)
            check_can_close(self.ctx.env, self.ctx.tasks)
            yield self.ctx.env.timeout(60_000)

    def close(self) -> None:
        self.closing = True
        for carrier in sorted(self._open):
            self._wake(carrier)

    def _wake(self, carrier: str) -> None:
        event = self._open.get(carrier)
        if event is not None and not event.triggered:
            event.succeed()

    def _ship_by(self, unit) -> int:
        orders = {unit.order_id} | {order_id for _, order_id, _, _ in unit.manifest}
        return min(self.ctx.master.orders[o].ship_by for o in orders)

    def _call(self, carrier: str) -> None:
        ctx = self.ctx
        self.index += 1
        load_id = f"LOAD-{self.index:03d}"
        trailer_id = f"TRL-O-{self.index:03d}"
        # The trailer goes to one of its own carrier's doors — the ones its freight has
        # been staged in front of all day.
        door = self.yard.door_for(carrier, self.site.busy)
        # Called now. A carrier running late presents later; the freight waits regardless,
        # so the cost lands where it really does — as staging dwell and dock queueing, not
        # as a trailer that magically absorbs the delay.
        appointment = ctx.now + self.disruptions.trailer_delay_ms(carrier, ctx.now)
        load = demand_mod.Load(id=load_id, carrier=carrier, door_id=door, cutoff=ctx.now, order_ids=[])
        trailer = demand_mod.Trailer(
            id=trailer_id, carrier=carrier, direction="OUT", appointment=appointment, load_id=load_id
        )
        ctx.master.loads[load_id] = load
        ctx.master.trailers[trailer_id] = trailer
        self._open[carrier] = None
        self.trailers.append(ctx.env.process(yard_flow.visit(
            ctx,
            self.site,
            trailer=trailer,
            door_id=door,
            doors=self.doors,
            work=lambda docked_at: self._live_load(carrier, load, trailer, door),
            settle_ms=90_000,
        )))

    def _live_load(self, carrier: str, load, trailer, door: str):
        """One loader works the trailer from docking to departure, as a door crew does.

        A loader per unit instead had each one drive back to the charge bank between units
        whenever nothing was queued: +58 km and +6 h in a day.
        """
        docked = self.ctx.now
        done = yield self.ctx.task(
            "LOADER",
            docked,
            door,
            lambda loader: self._load_trailer(loader, carrier, load, trailer, door, docked),
        )
        return done

    def _load_trailer(self, loader, carrier: str, load, trailer, door: str, docked: int):
        """Load staged freight as it comes until the trailer is full or due to leave."""
        ctx = self.ctx
        policy = config.active().policy.dispatch
        cap = demand_mod.UNITS_PER_TRAILER()
        aboard: list = []
        done = ctx.now
        while len(aboard) < cap:
            # Freight already staged always goes aboard; the deadlines below only stop the
            # trailer *waiting* for more. Stopping it loading instead sent late freight out
            # one unit per trailer: 594 trailers in a day.
            units = self.pending.get(carrier, [])
            if units:
                units.sort(key=lambda u: (self._ship_by(u), u.ready_at, u.actor_id))
                unit = units.pop(0)
                first = not aboard
                aboard.append(unit)
                done = yield from yard_flow.load_one(
                    ctx, loader=loader, load=load, trailer=trailer, door_id=door,
                    unit=unit, yard=self.yard, first=first,
                )
                continue
            leave_at = docked + int(policy.max_on_door_minutes * 60_000)
            if aboard:
                due = min(self._ship_by(u) for u in aboard) - int(policy.depart_before_ship_by_minutes * 60_000)
                leave_at = min(leave_at, due)
            if self.closing or ctx.now >= leave_at:
                break
            wake = self._open[carrier] = ctx.env.event()
            yield wake | ctx.env.timeout(leave_at - ctx.now)
        # This trailer takes no more; freight still waiting calls the next one.
        self._open.pop(carrier, None)
        load.cutoff = max((u.ready_at for u in aboard), default=docked)
        if self.pending.get(carrier) and not self.closing:
            self._call(carrier)
        return done


if __name__ == "__main__":
    raise SystemExit(main())
