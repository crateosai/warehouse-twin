"""Outbound — wave release through pick, pack and ship.

All three pick types share one flow. Each-pick fills a tote bound for packing,
case-pick builds a pallet across multiple faces, and a full-pallet pull goes
straight to staging. ``payload.pickType``
discriminates, exactly as the app's reducer expects.

Two things this module is careful about:

* **Sequencing is real.** A tour's stops are ordered by the routing strategy and the
  travel between them comes from the aisle graph, so an optimised strategy genuinely
  shortens the walk. Nothing about the win is cosmetic.
* **The surge is a queue, not an effect.** Totes arriving faster than four packers can
  work land in numbered queue positions in front of the stations. The backlog you see is
  the backlog in the data.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import simpy

import facility as fac_mod
import config
import pallet as pallet_mod
import picking
from demand import WINDOW_START, Order, OrderLine
from routing import Stop
from sim import SimContext, Worker
from flows import amr as amr_flow
from flows import asrs as asrs_flow
from flows import cartpick as cart_flow
from flows import replen as replen_flow

#: Stagger between tours released in the same wave, so a wave does not start as one blob.
TOUR_STAGGER_MS = 9_000

#: Takeaway/queue conveyor speed, metres per second.
def _CONVEYOR_SPEED() -> float:
    return config.active().policy.physics.conveyor_speed


@dataclass
class PackStation:
    """A pack bench and the accumulation queue in front of it.

    ``queue_ids`` is ordered nearest-the-bench first. A tote takes the nearest free
    position on arrival and stays there until it is packed, then leaves from where it sits.

    That is a buffer, not a conveyor, and it is deliberate: at peak the backlog is ~50
    totes, which as a single file would be sixty metres of lane. Shuffling every waiting
    tote forward on each completion would also double the event log to animate freight
    that, in a real accumulation area, does not move. What the earlier single-file version
    got wrong was letting a new tote drop into any gap — so it jumped the line — and
    leaving the line static while one tote sailed through it to the bench. Filling from the
    front and leaving from your own spot fixes both.
    """

    loc_id: str
    queue_ids: list[str]
    packer: str
    free_at: int
    build_loc: str = ""
    induct_loc: str = ""
    projected_at: int = 0
    #: One part-built pallet per carrier behind the bench — pack-out is carrier-pure,
    #: exactly as a real station runs it. Stacking whatever carrier came next onto one
    #: pallet put freight on the wrong truck.
    builds: dict = field(default_factory=dict)

    def rolls(self, carrier: str, at: int, litres: float, kg: float, timeout_ms: int) -> bool:
        """Whether this carton starts its carrier's next pallet: the one building is full, the
        carton does not fit it by cube or by weight (`pallet.py`), or its build timeout has run."""
        load, _, since, _ = self.builds.get(carrier, (None, 0, 0, ""))
        if load is None:
            return False
        return load.full() or not load.takes(litres, kg) or at - since > timeout_ms

    def slot_for(self, carrier: str, at: int, litres: float, kg: float, timeout_ms: int):
        """(group_key, slot, lane, seals) for this carton on its carrier's pallet. ``seals``
        names each pallet this carton closes and the cartons on it: its own where it fills it,
        and the one before where it did not fit that one and so starts the next."""
        load, group, since, key = self.builds.get(carrier, (None, 0, 0, ""))
        seals = []
        if self.rolls(carrier, at, litres, kg, timeout_ms):
            if not load.full() and at - since <= timeout_ms:
                seals.append((key, load.cartons))
            group += 1
            load = None
        if load is None:
            load, since, key = pallet_mod.Load(), at, f"{self.build_loc}#{carrier}#{group}"
        lanes = sorted({*self.builds, carrier})
        slot = load.cartons
        load.add(litres, kg)
        self.builds[carrier] = (load, group, since, key)
        if load.full():
            seals.append((key, load.cartons))
        return key, slot, lanes.index(carrier), seals
    occupied: set[int] = field(default_factory=set)

    def take_spot(self) -> int:
        """Claim the nearest free buffer position."""
        for index in range(len(self.queue_ids)):
            if index not in self.occupied:
                self.occupied.add(index)
                return index
        # Buffer full: the deepest position doubles up rather than the tote vanishing.
        return len(self.queue_ids) - 1

    def release_spot(self, index: int) -> None:
        self.occupied.discard(index)

    def spot(self, index: int) -> str:
        return self.queue_ids[min(index, len(self.queue_ids) - 1)]


@dataclass
class ToteArrival:
    """A tote handed to the takeaway conveyor, waiting to be assigned a pack station."""

    tote: str
    order: Order
    wave_id: str
    from_loc: str
    at: int
    units: int
    station_id: str = ""
    #: Buffer position claimed on arrival; released when the tote is packed out.
    spot_index: int = 0
    #: Extra bench handling this tote owes because its trip was batched with others.
    extra_pack_ms: int = 0


@dataclass
class StagedUnit:
    """A pallet or carton sitting in staging, waiting for its load.

    ``manifest`` is what is actually aboard, per order — for a wrapped carton pallet that
    is every carton on it. A pallet used to ship under only its *last* carton's order,
    which under-reported every other order it carried and let the manifest lie.
    """

    actor_id: str
    kind: str
    loc_id: str
    order_id: str
    ready_at: int
    service: str
    qty: int
    #: (carton_id, order_id, qty, service) per unit aboard; empty for single-order loads.
    manifest: list = field(default_factory=list)


def _back_out_to_stand(ctx: SimContext, worker, spot: str, lpn: str):
    """Move a jack from a staging lane to the nearest service stand. Returns when free.

    A worker does not stand in the lane they just filled — a dock has a service line in
    front of the lanes for exactly this. Modelled as a real move to a real location, so
    render continuity holds: the next task departs from the stand, not from the lane.
    Idle jacks standing in the lanes were the largest collision cluster in the building.
    """
    stand = ctx.stand_of.get(worker.id)
    if stand is None:
        taken = set(ctx.stand_of.values())
        free = [
            loc
            for loc in ctx.fac.locations.values()
            if loc.type == "STAGE_STAND" and loc.id not in taken
        ]
        if not free:
            raise RuntimeError("staging service line too small for the jack roster")
        sx = ctx.fac.locations[spot].pos[0]
        stand = min(free, key=lambda loc: (abs(loc.pos[0] - sx), loc.id)).id
        ctx.stand_of[worker.id] = stand
    leg = yield from ctx.go(lambda t: ctx.move(spot, stand, worker.speed, at=t, who=worker))
    at = leg.start
    ctx.log.emit(
        ts=at,
        type="PICK_MOVE",
        actor_id=worker.id,
        refs={"lpn": lpn},
        from_loc=spot,
        to_loc=stand,
        dur_ms=leg.dur_ms,
        payload={**leg.motion, "equipment": worker.equipment},
    )
    worker.at = stand
    return at + leg.dur_ms


def build_pack_stations(ctx: SimContext) -> list[PackStation]:
    stations: list[PackStation] = []
    packers = sorted(w.id for w in ctx.pool.of_role("PACKER"))
    benches = sorted(
        loc.id for loc in ctx.fac.locations.values() if loc.type == "PACK" and "-Q" not in loc.id
    )
    for i, bench in enumerate(benches):
        queue_ids = sorted(
            loc.id for loc in ctx.fac.locations.values() if loc.id.startswith(f"{bench}-Q")
        )
        stations.append(
            PackStation(
                loc_id=bench,
                queue_ids=queue_ids,
                packer=packers[i % len(packers)],
                free_at=0,
                build_loc=f"PB-{i + 1}",
                induct_loc=f"PACK-INDUCT-{i + 1}",
            )
        )
    return stations


# --------------------------------------------------------------------------------------
# Wave release
# --------------------------------------------------------------------------------------


#: How far ahead of its wave the replenishment plan runs.
def REPLEN_LEAD_MS() -> int:
    """How far ahead of its wave the replenishment plan runs."""
    return int(config.active().policy.waves.replen_lead_minutes * 60_000)


def release_wave(
    ctx: SimContext,
    *,
    wave_id: str,
    ts: int,
    orders: list[Order],
    stations: list[PackStation],
    yard: StageYard,
    staged: list[StagedUnit],
    pack_line: "PackLine",
    strategy,
):
    """One wave as a process: queue its replenishment ahead, then release its tours.

    Replenishment leads the wave. A WMS tops forward faces off *before* pickers are
    released against them; planning both at the same instant had pickers dispatched to a
    face and standing on the aisle line for up to twelve minutes while the reserve pallet
    was still on its way down — which the resting-place check duly reported as equipment
    abandoned mid-aisle. The replen tasks are queued at their own time, lead ahead of the
    release, and bound to reach trucks as they free.
    """
    env = ctx.env
    replen_at = max(ts - REPLEN_LEAD_MS() - replen_flow.REPLEN_LEAD_MS, WINDOW_START)
    if replen_at > env.now:
        yield env.timeout(replen_at - env.now)
    face_ready = _plan_replenishment(ctx, wave_id=wave_id, orders=orders)
    if ts > env.now:
        yield env.timeout(ts - env.now)
    release_now(
        ctx, wave_id=wave_id, ts=ts, orders=orders, face_ready=face_ready, stations=stations, yard=yard,
        staged=staged, pack_line=pack_line, strategy=strategy,
    )


def release_now(
    ctx: SimContext,
    *,
    wave_id: str,
    ts: int,
    orders: list[Order],
    face_ready: dict,
    stations: list[PackStation],
    yard: StageYard,
    staged: list[StagedUnit],
    pack_line: "PackLine",
    strategy,
    extra: dict | None = None,
) -> None:
    """A wave released now: its WAVE_RELEASE, and its lines to whichever picking runs. Its
    replenishment was planned before this (``face_ready``). ``extra`` is what a release by
    truck adds to the event's payload (`flows/release.py`)."""
    planned_lines = sum(len(o.lines) for o in orders)
    by_service: dict[str, int] = {}
    for order in orders:
        by_service[order.service] = by_service.get(order.service, 0) + len(order.lines)

    ctx.log.emit(
        ts=ts,
        type="WAVE_RELEASE",
        refs={"waveId": wave_id},
        payload={
            "plannedLines": planned_lines,
            "plannedByService": by_service,
            "orders": len(orders),
            **(extra or {}),
        },
    )

    # The each-pick lane is planned as tours rather than per order, because the pick
    # methodology decides whether one trip serves one order or several. Case and pallet
    # lines stay per order: a case pallet is built for an order and a full-pallet pull is
    # one SKU moving, and neither is something a cart batches.
    each_by_order = {
        order.id: [l for l in order.lines if l.pick_type == "EACH"] for order in orders
    }
    offset_of = {order.id: ts + i * TOUR_STAGGER_MS for i, order in enumerate(orders)}

    if amr_flow.robots_on():
        # Collaborative robots carry the each-pick lane: each order's lines go on the
        # robot board as a carton, and the robots take the most urgent at induct.
        amr_flow.release(
            ctx, orders=orders, lines_of=each_by_order, wave_id=wave_id, at=ts,
            pack_line=pack_line, strategy=strategy,
        )
    if asrs_flow.on():
        # A shuttle module takes the each-pick lane: the wave's lines are allocated
        # against it, cartonized, and worked at its goods-to-person stations.
        asrs_flow.release(ctx, orders=orders, lines_of=each_by_order, wave_id=wave_id, at=ts)
    if cart_flow.on():
        # Cart pickers carry the each-pick lane (the cart building): the wave's lines
        # go on the cart board as shipping cartons, and each tour takes the most urgent.
        cart_flow.release(
            ctx, orders=orders, lines_of=each_by_order, wave_id=wave_id, at=ts, pack_line=pack_line,
        )
    module_run = amr_flow.robots_on() or asrs_flow.on() or cart_flow.on()
    for tour in [] if module_run else picking.plan_tours(ctx, orders, each_by_order):
        _each_tour(
            ctx,
            tour=tour,
            wave_id=wave_id,
            at=min(offset_of[o.id] for o in tour.orders),
            face_ready=face_ready,
            stations=stations,
            staged=staged,
            pack_line=pack_line,
            strategy=strategy,
        )

    for i, order in enumerate(orders):
        offset = ts + i * TOUR_STAGGER_MS
        case_lines = [l for l in order.lines if l.pick_type == "CASE"]
        pallet_lines = [l for l in order.lines if l.pick_type == "PALLET"]

        # An order's cases go on as many pallets as they fill: a case takes the share of a
        # pallet its item's cases-per-pallet gives it (`pallet.py`).
        for lines in _case_pallets(ctx, case_lines):
            _case_run(
                ctx,
                order=order,
                lines=lines,
                wave_id=wave_id,
                at=offset,
                face_ready=face_ready,
                yard=yard,
                staged=staged,
                strategy=strategy,
            )
        # A line of two pallets is two pulls: a lift truck carries one. The line's pulls are
        # counted as they are sent and as they confirm, so the last to confirm closes the line.
        for line in pallet_lines:
            pulls = {"sent": 0, "confirmed": 0}
            left, part = line.qty, 0
            while left > 0:
                qty = min(left, pallet_mod.pallet_units(ctx.master.skus[line.sku]))
                _pallet_pull(
                    ctx,
                    order=order,
                    line=line,
                    qty=qty,
                    part=part,
                    pulls=pulls,
                    wave_id=wave_id,
                    at=offset,
                    yard=yard,
                    staged=staged,
                )
                left, part = left - qty, part + 1


def _plan_replenishment(
    ctx: SimContext, *, wave_id: str, orders: list[Order], hot: bool = False
) -> dict[str, simpy.Event]:
    """Aggregate the wave's demand per face and start a top-up for each that cannot cover it.

    Returns, per face being topped up, an event whose value is when its stock lands. On a day
    replenished in layers the controller raises the faces' needs instead (`flows/restock.py`),
    hot when the wave is being released as it is planned, and nothing waits on them.
    """
    if ctx.restock is not None:
        return ctx.restock.plan(wave_id=wave_id, orders=orders, hot=hot)
    if getattr(ctx, "asrs", None) is not None and config.active().policy.asrs.demand_decant:
        # A shuttle module is replenished at decant: on demand, its SKUs short for the truck go
        # to the front of decant (`flows/asrs.py::decant_for`).
        asrs_flow.decant_for(ctx, orders)
        return {}
    demand: dict[tuple[str, str], int] = {}
    for order in orders:
        for line in order.lines:
            if line.pick_type == "PALLET":
                continue
            slot = ctx.master.slot_of_sku.get(line.sku)
            if slot is None or slot.face_type == "ASRS":
                # A shuttle module is replenished at decant, by its own trigger.
                continue
            demand[(slot.face_id, line.sku)] = demand.get((slot.face_id, line.sku), 0) + line.qty

    face_ready: dict[str, simpy.Event] = {}
    for (face_id, sku), needed in sorted(demand.items()):
        slot = ctx.master.slots[face_id]
        # Replenish to cover the wave and rebuild the min, the way a real trigger works.
        target = max(needed, slot.replen_min)
        if ctx.on_hand_final(face_id, sku) >= target:
            continue
        if config.active().policy.replenish_to == "capacity":
            # Triggered the same way, and filled: the min/max rule.
            target = max(needed, slot.capacity)
        if not replen_flow.sources_for(ctx, sku, face_id, ctx.now):
            continue
        ready = face_ready[face_id] = ctx.env.event()
        ctx.tasks.append(ctx.env.process(
            replen_flow.replenish(
                ctx, face_id=face_id, sku=sku, needed=target, wave_id=wave_id, ready=ready
            )
        ))
    return face_ready


# --------------------------------------------------------------------------------------
# Each-pick -> tote -> pack -> sorter
# --------------------------------------------------------------------------------------


def _stops_for(ctx: SimContext, lines: list[OrderLine]) -> list[Stop]:
    stops: list[Stop] = []
    for line in lines:
        slot = ctx.master.slot_of_sku.get(line.sku)
        if slot is None:
            continue
        stops.append(Stop(loc_id=slot.face_id, aisle=slot.aisle, z=slot.z, payload=line))
    return stops


def _allocate(ctx: SimContext, stops: list[Stop]) -> None:
    """Commit a tour's stock at release, as a WMS does, until each stop picks it."""
    for stop in stops:
        ctx.allocate(stop.loc_id, stop.payload.sku, stop.payload.qty)


#: Stands in for "no time yet" when ordering stops around a replen still unbound.
_UNKNOWN_READY = 1 << 62


def _defer_starved(
    ctx: SimContext,
    *,
    worker: Worker,
    stops: list[Stop],
    face_ready: dict[str, int],
    at: int,
) -> list[Stop]:
    """Reorder a tour so a face with no stock yet is visited after the ones that have it.

    A picker whose next face will not be replenished for another quarter of an hour does
    not stand in front of the previous one until it is. They take the stops they can serve
    and come back. The model did the standing: because departure is timed so that arrival
    meets the face's ready time, the whole wait landed at the *previous* stop, motionless
    and — until ``waitMs`` existed — unmeasured.

    Greedy, and deliberately approximate. Distances here are straight lines at class speed
    rather than graph routes: this decides an *order*, and the real times come from the
    walk that follows. Routing every candidate pair through Dijkstra to choose a sequence
    would cost more than the sequence is worth.

    It draws no randomness. Handling time is taken as the midpoint of the configured range
    rather than sampled, because consuming rng here would shift every draw downstream and
    change a day that this reordering has no business changing.
    """
    policy = config.active().policy
    if len(stops) < 2 or not policy.picking.defer_starved_stops:
        return stops
    if not any(face_ready.get(stop.loc_id, 0) > at for stop in stops):
        return stops
    # Faces whose replen is not yet on its way have no known time: they go last.

    lo, hi = policy.times.pick_ms
    handle_estimate = (lo + hi) // 2
    speed = max(worker.speed, 0.1)

    def seconds_between(a: str, b: str) -> int:
        (ax, _, az), (bx, _, bz) = ctx.fac.locations[a].pos, ctx.fac.locations[b].pos
        return int(math.dist((ax, az), (bx, bz)) / speed * 1000)

    remaining = list(range(len(stops)))
    order: list[Stop] = []
    here = worker.at
    clock = at

    while remaining:
        arrival = {i: clock + seconds_between(here, stops[i].loc_id) for i in remaining}
        # Servable = the stock is there by the time we could get there. Among those, keep
        # the sequencing strategy's order — it is the one that minimises travel, and this
        # pass exists to remove waiting, not to second-guess the route.
        servable = [i for i in remaining if face_ready.get(stops[i].loc_id, 0) <= arrival[i]]
        if servable:
            nxt = servable[0]
        else:
            # Everything left is starved: take whichever frees up first, so the unavoidable
            # wait is spent once rather than once per stop.
            nxt = min(remaining, key=lambda i: (face_ready.get(stops[i].loc_id, 0), i))
        clock = max(arrival[nxt], face_ready.get(stops[nxt].loc_id, 0)) + handle_estimate
        here = stops[nxt].loc_id
        order.append(stops[nxt])
        remaining.remove(nxt)

    return order


def _walk_tour(
    ctx: SimContext,
    *,
    worker: Worker,
    stops: list[Stop],
    order: Order,
    wave_id: str,
    at: int,
    face_ready: dict[str, simpy.Event],
    pick_type: str,
    lpn: str,
    task_prefix: str,
    #: For a batched trip: which order and tote each line belongs to, and the extra
    #: handling the picker pays at the face for sorting to the cart. A single-order tour
    #: passes neither and behaves exactly as it always has.
    line_owner: dict | None = None,
    face_sort_ms: int = 0,
) -> tuple[int, int, str]:
    """Walk an ordered list of stops, picking at each, as a process step.

    Each leg is planned when it starts. Returns (end_ts, units, last_loc).
    """
    known = {
        face: (int(ev.value) if ev.triggered else _UNKNOWN_READY) for face, ev in face_ready.items()
    }
    stops = _defer_starved(ctx, worker=worker, stops=stops, face_ready=known, at=ctx.now)
    total_units = 0
    total_travel = 0
    total_stops = 0
    #: Time spent at *this* stop waiting for the worker in front of us. Per stop, like
    #: travelMs beside it, and for the same reason: a cumulative field reported on every
    #: confirm is summed n times by anything that folds the log, so a tour with twelve
    #: stops over-reports by roughly n squared over two. That is exactly how batch picking
    #: came to show a 65x congestion rise that was entirely an artefact of this counter.
    stop_queue = 0

    here = worker.at

    for index, stop in enumerate(stops):
        line: OrderLine = stop.payload  # type: ignore[assignment]
        # On a batched trip the line belongs to one of several orders on the cart, and
        # the picker pays to put it in the right place. On a discrete trip both are the
        # tour's own and the penalty is zero.
        owner, owner_lpn = (line_owner or {}).get(line.id, (order, lpn))
        handle = ctx.pick_ms(f"pick:{line.id}:{stop.loc_id}")
        # Waiting happens *before* departure, where the picker stands, not on top of the
        # face: the leg starts when the face will be free on arrival. The harness's
        # biggest remaining pair was two case pickers standing inside each other at one
        # face — both simply waiting their turn on it.
        #
        # Two different reasons a picker stands still, kept apart because they have two
        # different fixes. Contention is another worker on the face: more faces, or a
        # better sequence. Starvation is no stock on the face yet: a replenishment that
        # has not landed, which is a wave-release or replen-trigger problem and nothing to
        # do with congestion. Reporting them as one number made 12.2 h of starvation
        # invisible behind 0.8 h of queueing.
        src = here
        leg, work, stop_starve, stop_queue = yield from ctx.approach(
            stop.loc_id,
            handle,
            lambda t, src=src, dst=stop.loc_id: ctx.move(src, dst, worker.speed, at=t, who=worker),
            ready=face_ready.get(stop.loc_id),
        )
        if index == 0:
            # The approach leg is the first stop's travel, so the first row books it. Every
            # event in a tour belongs to exactly one task row; that is what makes the
            # ledger a partition of the log rather than a summary of it.
            leg_event = ctx.log.emit(
                ts=leg.start,
                type="PICK_ASSIGN",
                actor_id=worker.id,
                refs={
                    "orderId": order.id,
                    "waveId": wave_id,
                    "taskId": f"{task_prefix}-{order.id}",
                    "lpn": lpn,
                },
                from_loc=here,
                to_loc=stop.loc_id,
                dur_ms=leg.dur_ms,
                payload={
                    **leg.motion,
                    "pickType": pick_type,
                    "service": order.service,
                    "equipment": worker.equipment,
                    "stops": len(stops),
                },
            )
        else:
            leg_event = ctx.log.emit(
                ts=leg.start,
                type="PICK_MOVE",
                actor_id=worker.id,
                refs={"orderId": owner.id, "waveId": wave_id, "sku": line.sku, "lpn": owner_lpn},
                from_loc=here,
                to_loc=stop.loc_id,
                dur_ms=leg.dur_ms,
                payload={**leg.motion, "pickType": pick_type, "service": order.service},
            )
        total_travel += leg.dur_ms
        here = stop.loc_id
        worker.at = here
        now = work
        handle += face_sort_ms
        confirm = now + handle
        # Allocation, not observation: the draw is sized against what is still uncommitted
        # at this face, so two tours in the same wave cannot both claim the same units.
        ctx.allocate(stop.loc_id, line.sku, -line.qty)
        qty = max(0, min(line.qty, ctx.on_hand_final(stop.loc_id, line.sku)))

        if qty > 0:
            ctx.take(stop.loc_id, line.sku, qty, confirm)
        total_units += qty

        # A case pick moves a real box: it starts where the stock sits inside the racking
        # and ends on the load the operator is building. Emitting it is what makes the
        # flow of goods watchable at unit level rather than implied by a counter — and the
        # positions are read from the layout, so a box leaves the slot the WMS says it is
        # slotted in, not a decorative one.
        case_event = None
        if pick_type == "CASE" and qty > 0:
            case_id = ctx.lpn("CS")
            stored = fac_mod.stored_pos(ctx.fac, stop.loc_id)
            landed = ctx.fac.locations[stop.loc_id].pos
            case_event = ctx.log.emit(
                ts=now,
                type="PICK_MOVE",
                actor_id=case_id,
                refs={"orderId": owner.id, "waveId": wave_id, "sku": line.sku, "lpn": case_id},
                from_loc=stop.loc_id,
                to_loc=stop.loc_id,
                dur_ms=handle,
                payload={
                    "path": [
                        [round(stored[0], 2), round(stored[1], 2), round(stored[2], 2)],
                        [round(landed[0], 2), round(landed[1] + 0.9, 2), round(landed[2], 2)],
                    ],
                    "kind": "CASE",
                    "qty": qty,
                    "service": order.service,
                    # The load it is being built onto, and its place in the stack. The app
                    # resolves the chain — case rides pallet rides machine — so a case has
                    # no position of its own once it is aboard, and cannot drift from it.
                    "parent": owner_lpn,
                    "slot": total_stops,
                },
            )
            total_stops += 1

        exception = "SHORT_PICK" if qty < line.qty else None
        confirm_event = ctx.log.emit(
            ts=confirm,
            type="PICK_CONFIRM",
            actor_id=worker.id,
            refs={
                "orderId": owner.id,
                "orderLineId": line.id,
                "waveId": wave_id,
                "sku": line.sku,
                "lpn": owner_lpn,
                "taskId": f"{task_prefix}-{line.id}",
            },
            from_loc=stop.loc_id,
            payload={
                "qty": qty,
                "pickType": pick_type,
                "service": order.service,
                "travelMs": total_travel,
                "handleMs": handle,
                # This stop's wait behind another worker at the face. Congestion as a
                # measurable outcome rather than something you must watch the replay to
                # notice — and per stop, so folding the log adds it up once.
                "queueMs": stop_queue,
                # Time this stop stood still because the face had no stock yet. Per stop
                # like queueMs beside it, and for the same reason: a cumulative field
                # reported on every confirm is summed n times by anything folding the log.
                "waitMs": stop_starve,
                "exception": exception,
            },
        )

        ctx.log.ledger(
            id=f"{task_prefix}-{line.id}",
            type="PICK",
            status="SHORT" if exception else "DONE",
            operator_id=worker.id,
            equipment_id=worker.equipment,
            wave_id=wave_id,
            sku=line.sku,
            qty=qty,
            order_line_id=line.id,
            lpn=owner_lpn,
            from_loc=stop.loc_id,
            to_loc=lpn,
            zone=ctx.zone_of(stop.loc_id),
            assigned_ts=at,
            start_ts=now,
            end_ts=confirm,
            travel_ms=total_travel,
            handle_ms=handle,
            pick_type=pick_type,
            exception=exception,
            event_ids=[
                e["id"] for e in (leg_event, case_event, confirm_event) if e is not None
            ],
        )

        total_travel = 0
        worker.free_at = confirm
        yield ctx.env.timeout(confirm - ctx.now)

    return ctx.now, total_units, here


def _each_tour(
    ctx: SimContext,
    *,
    tour: picking.Tour,
    wave_id: str,
    at: int,
    face_ready: dict[str, simpy.Event],
    stations: list[PackStation],
    staged: list[StagedUnit],
    pack_line: "PackLine",
    strategy,
) -> None:
    """One trip onto the floor for the each-pick lane, serving one order or several.

    A tote per order in every methodology — what changes is how many the picker carries
    and where the sort is paid. Batching mixes orders into one trip and defers the split
    to pack; clustering keeps them apart on the cart and pays at every face. The work does
    not disappear when you batch, it moves, and modelling both ends is the only way a
    comparison shows that rather than just the travel saving.
    """
    stops = _stops_for(ctx, tour.all_lines())
    if not stops:
        return

    routed = strategy.route(stops, ctx.graph)
    _allocate(ctx, routed)
    ctx.task(
        "PICKER",
        at,
        routed[0].loc_id,
        lambda worker: _run_each_tour(
            ctx,
            worker=worker,
            tour=tour,
            routed=routed,
            wave_id=wave_id,
            at=at,
            face_ready=face_ready,
            stations=stations,
            pack_line=pack_line,
        ),
        equipment="ORDER_PICKER",
    )


def _run_each_tour(
    ctx: SimContext,
    *,
    worker: Worker,
    tour: picking.Tour,
    routed: list[Stop],
    wave_id: str,
    at: int,
    face_ready: dict[str, simpy.Event],
    stations: list[PackStation],
    pack_line: "PackLine",
):
    totes = {o.id: ctx.lpn("TOTE") for o in tour.orders}
    order = tour.primary
    tote = totes[order.id]
    line_owner = {
        line.id: (o, totes[o.id]) for o in tour.orders for line in tour.lines_of[o.id]
    }
    face_sort = 0
    if tour.is_multi:
        # Charged per stop, because put-to-cart is a per-line action: the picker decides
        # which order this unit belongs to every time they pick one.
        face_sort = picking.sort_penalty_ms(tour, "face") // max(1, len(routed))

    done, units, last_loc = yield from _walk_tour(
        ctx,
        worker=worker,
        stops=routed,
        order=order,
        line_owner=line_owner,
        face_sort_ms=face_sort,
        wave_id=wave_id,
        at=at,
        face_ready=face_ready,
        pick_type="EACH",
        lpn=tote,
        task_prefix="PCK",
    )

    # The picker delivers the tote to the pack induct — the tote does not carry itself.
    # Its only solo journey is the short conveyed hop from the induct to a queue spot,
    # emitted later by the pack simulation. Before this leg existed the tote materialised
    # at its last pick face and drove itself across the building while its picker left
    # for charge, which is exactly how it looked.
    # The packing station is chosen *now*, before the picker leaves the floor — least
    # projected backlog, ties to the nearest — and the tote is delivered to that station's
    # own induct. Choosing the station after delivery meant the drop-off point and the
    # bench that packed the tote agreed only a third of the time, which made the pack area
    # read as arbitrary. This is the same nominal-cycle balancing the pack simulation used
    # to redo for itself; deciding it once, here, is what makes the hand-off consistent
    # end to end.
    station = min(
        stations,
        key=lambda st: (
            max(st.projected_at, done),
            abs(ctx.fac.locations[st.induct_loc].pos[0] - ctx.fac.locations[last_loc].pos[0]),
            st.loc_id,
        ),
    )
    station.projected_at = max(station.projected_at, done) + _NOMINAL_PACK_MS
    induct = station.induct_loc
    # One picker fits at an induct. Leaving when it will be free on arrival is the
    # discipline every rack face already gets: without it two pickers set totes down on
    # the identical spot at distance zero.
    leg, handed_off, _, _ = yield from ctx.approach(
        induct, _INDUCT_DROP_MS, lambda t: ctx.move(last_loc, induct, worker.speed, at=t, who=worker)
    )
    done = leg.start
    # Every tote on the cart rides the same leg — one trip, one motion, one tote per
    # order aboard it. Splitting the units across them so the freight adds up: a batched
    # trip that reported its whole pick under one tote would ship the others as ghosts.
    units_of = {o.id: sum(l.qty for l in tour.lines_of[o.id]) for o in tour.orders}
    carried = sum(units_of.values()) or 1
    riders = [
        (totes[o.id], {"kind": "TOTE", "qty": round(units * units_of[o.id] / carried)})
        for o in tour.orders
    ]
    for actor_id, extra in [(worker.id, {"equipment": worker.equipment}), *riders]:
        ctx.log.emit(
            ts=done,
            type="PICK_MOVE",
            actor_id=actor_id,
            refs={"orderId": order.id, "waveId": wave_id, "lpn": tote},
            from_loc=last_loc,
            to_loc=induct,
            dur_ms=leg.dur_ms,
            payload={**leg.motion, "pickType": "EACH", "service": order.service, **extra},
        )
    worker.at = induct
    worker.free_at = handed_off

    # The totes join their bench's queue at the instant they are set down (phase 4).
    # A batched trip's split is paid at the bench, spread across the totes it produced.
    pack_penalty = picking.sort_penalty_ms(tour, "pack") // max(1, len(tour.orders))
    yield ctx.env.timeout(handed_off - ctx.now)
    for o in tour.orders:
        pack_line.arrive(
            ToteArrival(
                tote=totes[o.id],
                order=o,
                wave_id=wave_id,
                from_loc=induct,
                station_id=station.loc_id,
                at=handed_off,
                units=round(units * units_of[o.id] / carried),
                extra_pack_ms=pack_penalty,
            )
        )
    return


#: Nominal pack cycle, used only to balance arrivals across the four stations before the
#: exact service times are drawn.
_NOMINAL_PACK_MS = 65_000

#: How long a picker occupies an induct setting a tote down.
_INDUCT_DROP_MS = 8_000


class PackLine:
    """The pack stations: every tote a process that queues for its bench.

    A tote joins the accumulation buffer the instant its picker sets it down, takes the
    nearest free spot, and waits its turn for the bench — one tote at a time, first come
    first served, which is exactly a SimPy ``Resource`` of capacity one. The finished carton
    goes onto the stand behind the bench and is the pallet line's from then.

    This replaces a line fed between jobs with a bound on how far it could run ahead; the
    bound, and everything the feeding cadence could get wrong, are gone with it.
    """

    def __init__(self, ctx: SimContext, stations: list[PackStation], palletize: "PalletizeLine") -> None:
        self.ctx = ctx
        self.stations = {st.loc_id: st for st in stations}
        self.palletize = palletize
        self._bench = {sid: simpy.Resource(ctx.env, capacity=1) for sid in self.stations}

    def arrive(self, arrival: ToteArrival) -> None:
        """A tote is set down at its station's induct now."""
        self.ctx.tasks.append(self.ctx.env.process(self._tote(arrival)))

    def _tote(self, arrival: ToteArrival):
        ctx = self.ctx
        station = self.stations[arrival.station_id]
        arrival.spot_index = station.take_spot()
        spot = station.spot(arrival.spot_index)
        leg = ctx.move(arrival.from_loc, spot, _CONVEYOR_SPEED())
        ctx.log.emit(
            ts=ctx.now,
            type="TOTE_TO_PACK",
            actor_id=arrival.tote,
            refs={"orderId": arrival.order.id, "waveId": arrival.wave_id, "lpn": arrival.tote},
            from_loc=arrival.from_loc,
            to_loc=spot,
            dur_ms=leg.dur_ms,
            payload={
                "path": leg.path,
                "kind": "TOTE",
                "service": arrival.order.service,
                "qty": arrival.units,
                "queuePosition": arrival.spot_index,
            },
        )
        with self._bench[station.loc_id].request() as turn:
            yield turn
            carton = _pack_one(ctx, station=station, arrival=arrival, start=ctx.now)
            yield ctx.env.timeout(station.free_at - ctx.now)
        yield ctx.env.timeout(carton.at - ctx.now)
        self.palletize.carton(carton)


def _pack_one(
    ctx: SimContext,
    *,
    station: PackStation,
    arrival: ToteArrival,
    start: int,
) -> "BuiltCarton":
    """Move the head tote onto the bench, cartonise it, and induct the carton."""
    order = arrival.order
    from_spot = station.spot(arrival.spot_index)
    station.release_spot(arrival.spot_index)
    onto_bench = ctx.move(from_spot, station.loc_id, _CONVEYOR_SPEED())
    start_event = ctx.log.emit(
        ts=start,
        type="PACK_START",
        actor_id=arrival.tote,
        refs={"orderId": order.id, "waveId": arrival.wave_id, "lpn": arrival.tote},
        from_loc=from_spot,
        to_loc=station.loc_id,
        dur_ms=onto_bench.dur_ms,
        payload={
            # The last point is lifted to the bench top: a tote worked at a pack station
            # sits *on* the bench. Ending the path on the floor drew it clipping through
            # the table it is supposed to be on.
            "path": onto_bench.path[:-1] + [
                [onto_bench.path[-1][0], fac_mod.PACK_BENCH_TOP, onto_bench.path[-1][2]]
            ],
            "kind": "TOTE",
            "service": order.service,
            "station": station.loc_id,
        },
    )

    # A batched tote arrives mixed and the packer sorts it here. This is the other end
    # of the trade: batching collapses travel and inflates the bench.
    handle = ctx.pack_ms(f"pack:{arrival.order.id}:{arrival.wave_id}") + arrival.extra_pack_ms
    carton = ctx.lpn("CTN")
    on_bench = start + onto_bench.dur_ms
    cartonize_at = on_bench + handle // 2
    complete_at = on_bench + handle

    cartonize_event = ctx.log.emit(
        ts=cartonize_at,
        type="CARTONIZE",
        actor_id=station.packer,
        refs={"orderId": order.id, "waveId": arrival.wave_id, "lpn": carton},
        to_loc=station.loc_id,
        payload={
            "cartonId": carton,
            "cartonDims": pallet_mod.CARTON_DIMS,
            "kind": "CARTON",
            "service": order.service,
            "qty": arrival.units,
            "parentLpn": arrival.tote,
        },
    )
    complete_event = ctx.log.emit(
        ts=complete_at,
        type="PACK_COMPLETE",
        actor_id=station.packer,
        refs={"orderId": order.id, "waveId": arrival.wave_id, "lpn": carton},
        from_loc=station.loc_id,
        payload={
            "cartonId": carton,
            "qty": arrival.units,
            "handleMs": handle,
            "service": order.service,
            "parentLpn": arrival.tote,
            # Where the packer actually stands: at the working side of the bench, not in
            # it. A single point rather than a location, for the same reason a carton's
            # place in a stack is — it is a position at a workstation, not a place in the
            # building that anything routes to.
            "path": [
                [
                    round(ctx.fac.locations[station.loc_id].pos[0], 2),
                    0.0,
                    round(ctx.fac.locations[station.loc_id].pos[2] - fac_mod.PACK_STAND_DZ, 2),
                ]
            ],
        },
    )

    ctx.log.ledger(
        id=f"PAK-{carton}",
        type="PACK",
        status="DONE",
        operator_id=station.packer,
        wave_id=arrival.wave_id,
        sku="-",
        qty=arrival.units,
        lpn=carton,
        from_loc=station.loc_id,
        to_loc=carton,
        zone=ctx.zone_of(station.loc_id),
        assigned_ts=arrival.at,
        start_ts=start,
        end_ts=complete_at,
        travel_ms=0,
        handle_ms=handle,
        event_ids=[start_event["id"], cartonize_event["id"], complete_event["id"]],
    )

    station.free_at = complete_at

    # The packer sets the finished carton onto the pallet being built beside the bench —
    # in its own place in the stack, layer by layer, the way a pallet is really built.
    # Every carton used to land on the same point, so the stand held one carton-shaped
    # smudge instead of a pallet visibly filling up.
    #
    # The stack position is baked into the path rather than made a location, because it is
    # not a place in the building: it is where this carton sits on *this* pallet, and the
    # pallet is gone as soon as it is wrapped.
    # The pallet a carton lands on, and its place in the stack, are decided *here* — where
    # the cartons actually arrive — and run_palletize groups by that decision rather than
    # making its own. They were two counters: this one ran modulo eight while the wrap was
    # decided later on a count-or-timeout rule, so any timeout wrap put them out of step
    # and the next carton started halfway up a stack that was no longer there. Boxes
    # floating over an empty stand.
    #
    # This carton is not cartonized: it is the order's each lines, however much they are. The
    # pallet takes it at that cube and weight, so a pallet closes on the freight it carries.
    # A tote that came up short carries its share of what was ordered, as its units are
    # counted (`_walk_tour`).
    each = [(l.sku, l.qty) for l in order.lines if l.pick_type == "EACH"]
    litres, kg = pallet_mod.contents(ctx.master.skus, each)
    ordered = sum(qty for _, qty in each)
    share = min(1.0, arrival.units / ordered) if ordered else 0.0
    litres, kg = litres * share, kg * share
    bench = ctx.fac.locations[station.loc_id].pos
    return onto_pallet(
        ctx, station=station, carton=carton, order=order, wave_id=arrival.wave_id,
        from_loc=station.loc_id, from_point=[round(bench[0], 2), 1.0, round(bench[2], 2)],
        at=complete_at, units=arrival.units, litres=pallet_mod.carton_cube(litres), kg=kg,
    )


def onto_pallet(
    ctx: SimContext,
    *,
    station: PackStation,
    carton: str,
    order: Order,
    wave_id: str,
    from_loc: str,
    from_point: list[float],
    at: int,
    units: int,
    kg: float,
    litres: float | None = None,
    palletizer: str | None = None,
    placed: tuple[str, int, str] | None = None,
) -> "BuiltCarton":
    """Set a finished carton onto its carrier's pallet behind a pack station, from where it is.

    The packer does it from the bench; a sort lane's palletizer does it from the end of the
    lane. The pallet and the carton's place in its stack are decided here, where the cartons
    actually arrive, and the pallet line groups by that decision. A pallet takes cartons until
    the next does not fit by cube or by weight (`pallet.py`): ``kg`` is what is in the carton,
    and ``litres`` the cube it takes, its box unless given. On a day of scheduled trucks a sort
    lane decides them before its palletizer comes (`flows/trucks.py`), and ``placed`` is that
    decision: the pallet, the carton's place on it, and its spot.
    """
    litres = pallet_mod.carton_litres() if litres is None else litres
    seals: list = []
    if placed is None:
        carrier = ctx.master.carrier_of_order[order.id]
        group_key, slot, lane, seals = station.slot_for(carrier, at, litres, kg, BUILD_TIMEOUT_MS())
        build_loc = station.build_loc
    else:
        group_key, slot, build_loc = placed
        lane = None
    bx, by, bz = ctx.fac.locations[build_loc].pos
    if lane is not None and not getattr(station, "spots", ()):
        # This carrier's pallet spot in the short row behind the bench.
        bx += (lane - 2) * 1.4
    # A pallet is built as one is by hand: layers that cover the deck, each carton set down in
    # its own place, the pallet's length along the building's x. The last leg always runs
    # across the pallet: the app turns a carton to its last direction of travel and then draws
    # it at ``size``, which already says which way the carton lies, so a leg that turned with
    # the carton would turn it twice.
    stack = pallet_mod.stack()
    layer, along, across = stack.place(slot)
    size = stack.size()
    x, z = round(bx + along, 3), round(bz + across, 3)
    y = round(by + pallet_mod.PALLET_DECK + layer * size[1], 3)
    path = [from_point, [x, round(y + 0.06, 3), round(z + 0.3, 3)], [x, y, z]]
    ctx.log.emit(
        ts=at,
        type="PALLETIZE",
        actor_id=carton,
        refs={"orderId": order.id, "waveId": wave_id, "lpn": carton},
        from_loc=from_loc,
        to_loc=build_loc,
        dur_ms=CARTON_TO_PALLET_MS(),
        payload={
            "path": path,
            "kind": "CARTON",
            # The sort-lane palletizer can differ from the worker who moved the carton.
            **({"by": palletizer} if palletizer else {}),
            "qty": units,
            "service": order.service,
            "slot": slot,
            # The carton as it lies on the pallet, in metres: along its length, up, across.
            "size": [round(v, 3) for v in size],
            # What the pallet counts it at: the weight of its contents and the cube it takes.
            "kg": round(kg, 2),
            "litres": round(litres, 1),
        },
    )
    return BuiltCarton(
        carton=carton,
        order=order,
        wave_id=wave_id,
        build_loc=build_loc,
        group=group_key,
        at=at + CARTON_TO_PALLET_MS(),
        units=units,
        layer=layer,
        litres=litres,
        kg=kg,
        seals=seals,
    )


def CARTON_TO_PALLET_MS() -> int:
    """The lift that puts a carton onto the stand pallet."""
    return config.active().policy.times.carton_to_pallet_ms


def BUILD_TIMEOUT_MS() -> int:
    """How long a stand waits for a pallet to fill before wrapping what it has."""
    return config.active().policy.times.build_timeout_ms


def WRAP_MS() -> int:
    """Wrapping a finished pallet before it moves."""
    return config.active().policy.times.wrap_ms


class StageYard:
    """Staging lanes grouped by carrier, in front of that carrier's doors.

    Freight was staged round-robin across every lane in the building, so a load's pallets
    ended up scattered the length of the dock and a loader walked past four other
    carriers' freight to build one trailer. A DC assigns doors to carriers and stages each
    carrier's freight in the lanes in front of its own doors, so a load is one block you
    can see and the put-away distance is short.

    Overflow is explicit rather than silent: when a carrier's block is full the next lane
    comes from the shared remainder, which is what a real dock does when a lane backs up.
    """

    def __init__(self, ctx: SimContext) -> None:
        doors = sorted(
            (loc for loc in ctx.fac.locations.values() if loc.type == "DOCK_OUT"),
            key=lambda loc: loc.pos[0],
        )
        carriers = [cid for cid, _name, _code in ctx.master.carriers]
        spots = sorted(
            (loc for loc in ctx.fac.locations.values() if loc.type == "STAGE"),
            key=lambda loc: (loc.pos[0], loc.pos[2]),
        )

        # Lanes split into equal contiguous bands, one per carrier — by *volume share*,
        # not by how many doors happen to sit in front of them. Allocating by door count
        # starved the carriers that own one door: their band wrapped while pallets were
        # still standing in it and four ended up on the same lane.
        self._by_carrier: dict[str, list[str]] = {}
        for i, carrier in enumerate(carriers):
            lo = i * len(spots) // len(carriers)
            hi = (i + 1) * len(spots) // len(carriers)
            self._by_carrier[carrier] = [loc.id for loc in spots[lo:hi]]

        # Then every door goes to the carrier whose band it stands in front of, so each
        # carrier's trailers dock where its freight already is. Assigning doors from bands
        # rather than the other way round keeps all eight in use.
        self.doors_of: dict[str, list[str]] = {c: [] for c in carriers}
        centre = {
            c: sum(ctx.fac.locations[s].pos[0] for s in lanes) / len(lanes)
            for c, lanes in self._by_carrier.items()
        }
        self._centre = centre
        for door in doors:
            nearest = min(carriers, key=lambda c: abs(centre[c] - door.pos[0]))
            self.doors_of[nearest].append(door.id)
        # A carrier whose band sits past the end of the dock line still needs a door.
        for carrier in carriers:
            if not self.doors_of[carrier]:
                self.doors_of[carrier] = [
                    min(doors, key=lambda d: abs(d.pos[0] - centre[carrier])).id
                ]

        #: When each lane frees. A lane is taken at staging and released at the exact
        #: moment the loader's forks lift its pallet — dispatch feeds that time back in.
        self._lane_free: dict[str, int] = {}
        self._occupants: dict[str, int] = {}
        self._door_x = {loc.id: loc.pos[0] for loc in doors}
        self._lane_x = {
            loc.id: loc.pos[0]
            for loc in ctx.fac.locations.values()
            if loc.type == "STAGE"
        }
        self.forced_shares = 0

    def take(self, carrier: str, at: int) -> str:
        """The longest-free lane that is actually free at `at` — exclusive occupancy.

        The old cursor was blind: it rotated through the band regardless of whether the
        lane's pallet had left, which is where two pallets on one lane came from. If every
        lane is genuinely occupied the take still succeeds (freight cannot wait nowhere)
        but is counted, so capacity pressure is a number rather than a silent overlap.
        """
        lanes = self._by_carrier[carrier]
        free = [l for l in lanes if self._lane_free.get(l, 0) <= at]
        # A lane in a column no pallet is waiting in. The rows of a column
        # are 0.9 m apart and a jack is 2.4 m long, so a machine in one row of a column
        # stands across the others: filling a column front to back put the jack bringing a
        # pallet in behind the loader lifting the one in front, and one waited on the other
        # standing on the build stand or in the lane. Spread across columns, they meet less.
        busy = {}
        for l, t in self._lane_free.items():
            if t > at:
                busy[l[:5]] = busy.get(l[:5], 0) + 1
        free.sort(key=lambda l: busy.get(l[:5], 0))
        if not free:
            # The band is full at the surge; borrow a physically free lane from a
            # neighbouring band, nearest to this carrier's own, before ever overlapping.
            centre = self._centre[carrier]
            free = [
                l
                for ls in self._by_carrier.values()
                for l in ls
                if self._lane_free.get(l, 0) <= at
            ]
            free.sort(key=lambda l: (busy.get(l[:5], 0), abs(self._lane_x[l] - centre), l))
        if free:
            lane = free[0]
        else:
            # Nothing anywhere is free: the apron is genuinely over capacity. Spread by
            # occupancy so the overflow is one extra pallet on many lanes, never a pile
            # on one — and count it, so capacity pressure stays a number.
            self.forced_shares += 1
            lane = min(
                (l for ls in self._by_carrier.values() for l in ls),
                key=lambda l: (self._occupants.get(l, 0), l),
            )
        self._occupants[lane] = self._occupants.get(lane, 0) + 1
        # Busy until dispatch reports the real pickup; a lane is never silently reused.
        self._lane_free[lane] = 1 << 62
        return lane

    def release(self, lane: str, at: int) -> None:
        self._lane_free[lane] = at
        self._occupants[lane] = max(0, self._occupants.get(lane, 0) - 1)

    def door_for(self, carrier: str, booked) -> str:
        """The carrier's own door that frees soonest — borrowing a neighbour if queued.

        With eight doors and five carriers, someone owns one door, and at the midday peak
        a one-door carrier queued trailers for hours while its staged freight held lanes
        the whole time — lane dwell is downstream of door throughput. A carrier prefers
        its own doors (its freight is staged in front of them) and borrows another
        carrier's door only when its best own door has a trailer queued behind the one on
        it, and that one has none. ``booked(door)`` counts trailers on their way to, waiting for or at the
        door: a door's free time is not known on the clock until its trailer leaves, but one trailer is about half an hour on a door. The walk is longer; the
        queue is shorter.

        Which neighbour matters. This used to sort the whole dock line by free time with a
        tie-break that evaluated to a constant, so the borrowed door was whichever id came
        first — and a load staged at the east end of the apron was sent to a door forty
        metres west of its own freight. A borrow is a trade of walk for wait; there is no
        reason to pay more walk than the trade needs.
        """
        own = self.doors_of[carrier]
        best = min(own, key=lambda d: (booked(d), d))
        # One trailer booked is usually the full one about to pull off (live loading calls
        # the next as the last fills); borrowing then sent 5 of 77 loads to a door over
        # 20 m from their freight. A queue behind it is the half hour worth walking for.
        if booked(best) <= 1:
            return best
        idle = [d for ds in self.doors_of.values() for d in ds if booked(d) == 0]
        if not idle:
            return best
        centre = self._centre[carrier]
        return min(idle, key=lambda d: (abs(self._door_x[d] - centre), d))


@dataclass
class BuiltCarton:
    """A carton stacked on the pallet being built at a pack station."""

    carton: str
    order: Order
    wave_id: str
    build_loc: str
    group: str
    at: int
    units: int
    #: Its layer on the pallet, the bottom one 0.
    layer: int = 0
    #: The cube it takes on the pallet and what it weighs.
    litres: float = 0.0
    kg: float = 0.0
    #: The pallets its arrival closes, each with the cartons on it (`PackStation.slot_for`).
    seals: list = field(default_factory=list)


class PalletizeLine:
    """The pallet stands: a pallet closes when it is full by cube, when the next carton does
    not fit it by cube or by weight, or when its build timeout runs out (`pallet.py`).

    Each carton lands on its stand at its own instant; a stand's first carton starts that
    pallet's timer. A pallet that came due at 07:05 used to stay open
    until the next job fed the line — cartons waited a median of 20 minutes against a
    12-minute policy — and closures fed out of order handed early pallets a shipper pool
    already booked for later work. On the clock, a pallet closes at the moment it is due
    and closures happen in time order by construction.
    """

    def __init__(self, ctx: SimContext, yard: StageYard, staged, on_staged) -> None:
        self.ctx = ctx
        self.yard = yard
        self.staged = staged
        self.on_staged = on_staged
        self._stands: dict[str, list[BuiltCarton]] = {}
        #: Pallets closed where their cartons were placed, and the cartons each waits for.
        self._sealed: dict[str, int] = {}

    def carton(self, carton: BuiltCarton) -> None:
        """A carton lands on its pallet now."""
        stand = self._stands.setdefault(carton.group, [])
        stand.append(carton)
        if len(stand) == 1:
            self.ctx.tasks.append(self.ctx.env.process(self._timeout(carton.group, stand)))
        # The place decided which pallets this carton closes (`PackStation.slot_for`); each
        # is wrapped once every carton placed on it has landed.
        self._sealed.update(carton.seals)
        # In a fixed order, the pallet before and then its own: a set's order is not the same
        # from run to run, and a day is the same bundle every time it is generated.
        for group in dict.fromkeys([*(key for key, _ in carton.seals), carton.group]):
            if group in self._sealed and len(self._stands.get(group, ())) >= self._sealed[group]:
                del self._sealed[group]
                self._wrap(self._stands.pop(group), self.ctx.now)

    def _timeout(self, group: str, stand: list[BuiltCarton]):
        yield self.ctx.env.timeout(BUILD_TIMEOUT_MS())
        if self._stands.get(group) is stand:
            self._sealed.pop(group, None)
            self._wrap(self._stands.pop(group), self.ctx.now)

    def _wrap(self, cartons: list[BuiltCarton], closed_at: float, on_lifted=None) -> None:
        _wrap_stand(
            self.ctx, cartons, self.yard, self.staged, closed_at=int(closed_at), on_staged=self.on_staged,
            on_lifted=on_lifted,
        )


def _wrap_stand(
    ctx: SimContext, cartons: list, yard: StageYard, staged: list, *, closed_at: int, on_staged=None, on_lifted=None
) -> None:
    if not cartons:
        return
    stand = cartons[-1].build_loc
    # Wrapping starts when the pallet closed — on its last carton if it filled, on the
    # timeout if it did not — never when the caller got round to looking at it.
    ready = closed_at if ctx.shifts is not None else closed_at + WRAP_MS()

    def run(worker: Worker):
        yield from _run_wrap(ctx, worker, cartons, yard, staged, stand=stand, closed_at=closed_at, on_lifted=on_lifted)
        if on_staged is not None:
            on_staged(staged)

    ctx.task("SHIPPER", ready, stand, run)


def _run_wrap(
    ctx: SimContext,
    worker: Worker,
    cartons: list,
    yard: StageYard,
    staged: list,
    *,
    stand: str,
    closed_at: int,
    on_lifted=None,
):
    pallet = ctx.lpn("PLT")
    # One shipper works a stand at a time; the queue is served from wherever the
    # shipper already is, same as every other stand point in the building.
    here = worker.at
    # The lane is chosen as the shipper sets off, and it sets off only once the way from the
    # stand to the lane is clear. The pallet is wrapped before the task is
    # given out, so a shipper has nothing to wait for at the stand but its way out — and
    # waiting for that on the stand put it inside the furniture, 219 samples a day.
    spot = yard.take(ctx.master.carrier_of_order[cartons[-1].order.id], ctx.now)
    yield from ctx.wait_way(stand, spot, worker)
    approach, at_stand, _, _ = yield from ctx.approach(
        stand, WRAP_MS(), lambda t: ctx.move(here, stand, worker.speed, at=t, who=worker)
    )
    start = approach.start
    approach_event = ctx.log.emit(
        ts=start,
        type="PALLETIZE",
        actor_id=worker.id,
        refs={"lpn": pallet, "orderId": cartons[-1].order.id},
        from_loc=worker.at,
        to_loc=stand,
        dur_ms=approach.dur_ms,
        payload={**approach.motion, "equipment": worker.equipment},
    )
    worker.at = stand
    worker.free_at = at_stand
    yield ctx.env.timeout(at_stand - ctx.now)

    if ctx.shifts is not None:
        worker.free_at = ctx.now + WRAP_MS()
        yield ctx.env.timeout(WRAP_MS())

    leg = yield from ctx.go(lambda t: ctx.move(stand, spot, worker.speed, at=t, who=worker))
    lifted = leg.start
    # The pallet is off its spot as the jack moves off with it, and the spot is the lane's
    # again, where a lane builds by truck (`flows/trucks.py`).
    if on_lifted is not None:
        on_lifted()
    # Two actors travel, so two events. The cartons are consumed into the pallet and
    # named here so the app can retire them: a carton left visible after it has been
    # built onto a pallet is counted twice on screen and never leaves.
    haul_events = []
    for actor_id, extra in (
        (pallet, {"kind": "PALLET", "qty": sum(c.units for c in cartons),
                  "cartons": len(cartons), "consumed": [c.carton for c in cartons],
                  # A pallet says how many layers it stands, how high and on what footprint, so
                  # the app draws its load as the stack it was, and what it weighs and takes.
                  "layers": max(c.layer for c in cartons) + 1,
                  "stackHeight": round((max(c.layer for c in cartons) + 1) * pallet_mod.stack().size()[1], 3),
                  "stackFootprint": [round(v, 3) for v in pallet_mod.stack().footprint()],
                  "kg": round(sum(c.kg for c in cartons), 1),
                  "litres": round(sum(c.litres for c in cartons), 1)}),
        (worker.id, {"equipment": worker.equipment}),
    ):
        haul_events.append(ctx.log.emit(
            ts=lifted,
            type="PALLETIZE",
            actor_id=actor_id,
            refs={"lpn": pallet, "orderId": cartons[-1].order.id},
            from_loc=stand,
            to_loc=spot,
            dur_ms=leg.dur_ms,
            payload={**leg.motion, "service": cartons[-1].order.service, **extra},
        ))

    arrive = lifted + leg.dur_ms

    ctx.log.ledger(
        id=f"STG-{pallet}",
        type="STAGE",
        status="DONE",
        operator_id=worker.id,
        equipment_id=worker.equipment,
        sku="-",
        qty=sum(c.units for c in cartons),
        lpn=pallet,
        from_loc=stand,
        to_loc=spot,
        zone=ctx.zone_of(spot),
        assigned_ts=closed_at,
        start_ts=start,
        end_ts=arrive,
        travel_ms=approach.dur_ms + leg.dur_ms,
        handle_ms=WRAP_MS(),
        event_ids=[approach_event["id"]] + [e["id"] for e in haul_events],
    )
    worker.free_at = arrive
    yield ctx.env.timeout(arrive - ctx.now)
    worker.free_at = yield from _back_out_to_stand(ctx, worker, spot, pallet)
    staged.append(
        StagedUnit(
            actor_id=pallet,
            kind="PALLET",
            loc_id=spot,
            order_id=cartons[-1].order.id,
            ready_at=arrive,
            service=cartons[-1].order.service,
            qty=sum(c.units for c in cartons),
            # Everything aboard, per carton — this is the manifest the ship confirms
            # walk, so every order on a mixed pallet is confirmed, not just the last.
            manifest=[
                (c.carton, c.order.id, c.units, c.order.service) for c in cartons
            ],
        )
    )

# Grouped by the decision pack already made, so the stack a carton was placed into is
# the pallet it leaves on.

# --------------------------------------------------------------------------------------
# Case pick / pallet build, and full-pallet pull
# --------------------------------------------------------------------------------------


def _case_pallets(ctx: SimContext, lines: list[OrderLine]) -> list[list[OrderLine]]:
    """An order's case lines as the pallets they build, in line order: a line that would take
    the pallet past full starts the next. A line of more cases than one pallet holds is not
    split and rides alone."""
    pallets: list[list[OrderLine]] = []
    share = 0.0
    for line in lines:
        takes = pallet_mod.case_share(ctx.master.skus[line.sku], line.qty)
        if pallets and share + takes <= 1.0 + 1e-9:
            pallets[-1].append(line)
            share += takes
        else:
            pallets.append([line])
            share = takes
    return pallets


def _case_run(
    ctx: SimContext,
    *,
    order: Order,
    lines: list[OrderLine],
    wave_id: str,
    at: int,
    face_ready: dict[str, simpy.Event],
    yard: StageYard,
    staged: list[StagedUnit],
    strategy,
) -> None:
    """An operator builds a pallet across many case faces, then takes it to staging."""
    stops = _stops_for(ctx, lines)
    if not stops:
        return

    routed = strategy.route(stops, ctx.graph)
    _allocate(ctx, routed)
    ctx.task(
        "PICKER",
        at,
        routed[0].loc_id,
        lambda worker: _run_case_run(
            ctx,
            worker=worker,
            order=order,
            routed=routed,
            wave_id=wave_id,
            at=at,
            face_ready=face_ready,
            yard=yard,
            staged=staged,
        ),
        equipment="PALLET_JACK",
    )


def _run_case_run(
    ctx: SimContext,
    *,
    worker: Worker,
    order: Order,
    routed: list[Stop],
    wave_id: str,
    at: int,
    face_ready: dict[str, simpy.Event],
    yard: StageYard,
    staged: list[StagedUnit],
):
    pallet = ctx.lpn("PLT")

    done, units, last_loc = yield from _walk_tour(
        ctx,
        worker=worker,
        stops=routed,
        order=order,
        wave_id=wave_id,
        at=at,
        face_ready=face_ready,
        pick_type="CASE",
        lpn=pallet,
        task_prefix="CAS",
    )

    yield from _to_staging(
        ctx,
        worker=worker,
        order=order,
        wave_id=wave_id,
        unit_id=pallet,
        from_loc=last_loc,
        at=done,
        units=units,
        yard=yard,
        staged=staged,
        pick_type="CASE",
    )


def _pallet_pull(
    ctx: SimContext,
    *,
    order: Order,
    line: OrderLine,
    qty: int,
    part: int,
    pulls: dict,
    wave_id: str,
    at: int,
    yard: StageYard,
    staged: list[StagedUnit],
) -> None:
    """A lift truck pulls a full pallet from bulk straight to staging — no pack, no sorter.
    ``qty`` is the one pallet's units, ``part`` which of its line's pallets it is, and
    ``pulls`` the line's count of pulls sent and confirmed."""
    blocks = [b for b in ctx.master.bulk_of_sku.get(line.sku, []) if ctx.on_hand_final(b, line.sku) > 0]
    if not blocks:
        return
    source = blocks[0]
    pulls["sent"] += 1
    ctx.allocate(source, line.sku, qty)
    ctx.task(
        "PICKER",
        at,
        source,
        lambda worker: _run_pallet_pull(
            ctx, worker=worker, order=order, line=line, want=qty, part=part, pulls=pulls, source=source,
            wave_id=wave_id, at=at, yard=yard, staged=staged,
        ),
        equipment="FORKLIFT",
    )


def _run_pallet_pull(
    ctx: SimContext,
    *,
    worker: Worker,
    order: Order,
    line: OrderLine,
    want: int,
    part: int,
    pulls: dict,
    source: str,
    wave_id: str,
    at: int,
    yard: StageYard,
    staged: list[StagedUnit],
):
    pallet = ctx.lpn("PLT")
    # The line's first pallet keeps the line's own task and draw, as a one-pallet line has them.
    task = f"PLP-{line.id}" if part == 0 else f"PLP-{line.id}.{part}"
    handle = ctx.putaway_ms(f"pull:{line.id}:{source}" if part == 0 else f"pull:{line.id}:{source}:{part}")
    # A bulk block is one stand point like any face: queue before departing.
    here = worker.at
    approach, at_block, _, _ = yield from ctx.approach(
        source, handle, lambda t: ctx.move(here, source, worker.speed, at=t, who=worker)
    )
    now = approach.start
    assign_event = ctx.log.emit(
        ts=now,
        type="PICK_ASSIGN",
        actor_id=worker.id,
        refs={"orderId": order.id, "waveId": wave_id, "sku": line.sku, "lpn": pallet},
        from_loc=worker.at,
        to_loc=source,
        dur_ms=approach.dur_ms,
        payload={
            **approach.motion,
            "pickType": "PALLET",
            "service": order.service,
            "equipment": worker.equipment,
        },
    )
    now = at_block
    confirm = now + handle
    ctx.allocate(source, line.sku, -want)
    qty = min(want, ctx.on_hand_final(source, line.sku))
    ctx.take(source, line.sku, qty, confirm)
    # Every pull of a line but the last to confirm is a part of it (`docs/data-contract.md`),
    # so a line of two pallets counts as one line picked.
    pulls["confirmed"] += 1
    last = pulls["confirmed"] >= pulls["sent"]

    confirm_event = ctx.log.emit(
        ts=confirm,
        type="PICK_CONFIRM",
        actor_id=worker.id,
        refs={
            "orderId": order.id,
            "orderLineId": line.id,
            "waveId": wave_id,
            "sku": line.sku,
            "lpn": pallet,
            "taskId": task,
        },
        from_loc=source,
        payload={
            "qty": qty,
            "pickType": "PALLET",
            "service": order.service,
            "travelMs": approach.dur_ms,
            "handleMs": handle,
            **({} if last else {"part": True}),
        },
    )

    ctx.log.ledger(
        id=task,
        type="PICK",
        status="DONE",
        operator_id=worker.id,
        equipment_id=worker.equipment,
        wave_id=wave_id,
        sku=line.sku,
        qty=qty,
        order_line_id=line.id,
        lpn=pallet,
        from_loc=source,
        to_loc=pallet,
        zone=ctx.zone_of(source),
        assigned_ts=at,
        start_ts=now,
        end_ts=confirm,
        travel_ms=approach.dur_ms,
        handle_ms=handle,
        pick_type="PALLET",
        event_ids=[assign_event["id"], confirm_event["id"]],
    )

    worker.at = source
    worker.free_at = confirm
    yield ctx.env.timeout(confirm - ctx.now)

    yield from _to_staging(
        ctx,
        worker=worker,
        order=order,
        wave_id=wave_id,
        unit_id=pallet,
        from_loc=source,
        at=confirm,
        units=qty,
        yard=yard,
        staged=staged,
        pick_type="PALLET",
    )


def _to_staging(
    ctx: SimContext,
    *,
    worker: Worker,
    order: Order,
    wave_id: str,
    unit_id: str,
    from_loc: str,
    at: int,
    units: int,
    yard: StageYard,
    staged: list[StagedUnit],
    pick_type: str,
):
    """Carry a built pallet to a staging spot and leave it for its load (a process step)."""
    spot = yard.take(ctx.master.carrier_of_order[order.id], at)

    leg = yield from ctx.go(lambda t: ctx.move(from_loc, spot, worker.speed, at=t, who=worker))
    at = leg.start

    # Two actors travel, so two events. The operator hauls the built pallet to staging and
    # the pallet is a visible unit load in its own right; emitting only one of them would
    # teleport the other.
    ctx.log.emit(
        ts=at,
        type="PICK_MOVE",
        actor_id=worker.id,
        refs={"orderId": order.id, "waveId": wave_id, "lpn": unit_id},
        from_loc=from_loc,
        to_loc=spot,
        dur_ms=leg.dur_ms,
        payload={
            **leg.motion,
            "service": order.service,
            "pickType": pick_type,
            "equipment": worker.equipment,
        },
    )
    ctx.log.emit(
        ts=at,
        type="PICK_MOVE",
        actor_id=unit_id,
        refs={"orderId": order.id, "waveId": wave_id, "lpn": unit_id},
        from_loc=from_loc,
        to_loc=spot,
        dur_ms=leg.dur_ms,
        payload={
            **leg.motion,
            "kind": "PALLET",
            "service": order.service,
            "pickType": pick_type,
            "qty": units,
        },
    )
    arrive = at + leg.dur_ms

    worker.at = spot
    worker.free_at = arrive

    staged.append(
        StagedUnit(
            actor_id=unit_id,
            kind="PALLET",
            loc_id=spot,
            order_id=order.id,
            ready_at=arrive,
            service=order.service,
            qty=units,
        )
    )
