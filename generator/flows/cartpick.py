"""Cart picking with a handheld in a pick module (the cart building).

The each-pick operation a shuttle module replaces, in the same building shell and against
the same order book: people-height shelving worked from pick aisles, and a person walking a
cart of shipping cartons round it.

1. **Set-up.** At a station on the module's front, the picker takes the most urgent cartons
   waiting, by ship-by time, as many as the cart carries, labels a carton built ahead for
   each and scans it into a position on the cart.
2. **Picks.** The picker walks the module's pick loop, up one aisle and down the next, and
   stops the cart at every bay the cartons need. At each they find the slot, scan it, take
   the units, put them to the carton the handheld names and confirm. A short is accepted: the
   picker confirms what the slot holds and the carton goes on without the rest.
3. **Drop-off.** Back at a station, the picker closes each carton and sets it on the takeaway
   belt, which carries it over the main aisle to the sorter, its lane and its pallet, as a
   shuttle module's cartons go (`flows/amr.py` owns that end of the building).

Cartons wait on a board. A wave's release cartonizes each order's lines in pick-path order,
with the carton a goods-to-person station fills (`flows/asrs.py::cartonize`), so the two
buildings face the same cartons as near as the pick path allows; it puts them on the board
and queues enough tours to carry them, bound late to the picker who can start soonest. A tour
takes its cartons when it is bound, so the most urgent go first whoever takes them.

One cart to a bay and one to a station, as one robot to each on a robot run, and by the same
means (`flows/amr.py::_points`): a cart claims the point it is going to before it leaves for
it, and keeps the one it stands on until it moves off. A truck replenishing a bay claims it
the same way. Every tour walks the loop in the same order, so a cart at a bay only ever waits
for a bay further along it, or for a station; and a cart never waits long at a station for
its first bay, so every station frees and every wait ends. Unclaimed, a cart waiting for its
way to a station had no hold on it, and each cart behind it went to the same one: carts
stood ten minutes for stations that had been free.

Two carts to a bay where the policy says so (`config.CartConfig.carts_per_bay`). A bay is
3.33 m of shelving and a cart with its picker 1.2 m, so the second stands on the same face
line, 1.5 m behind the bay's own point on the loop (`facility.cart_stand_id`). That stand is
the bay's way in: a cart going to the bay's own point drives through it. So a cart claims the
way in first and holds it until it is where it is going: on to the bay's own point if no cart
is there, giving the way in up as it arrives, else it stops and picks at the second stand.
The cart at the second stand is boxed in by the one ahead of it and leaves after it; that wait
is booked as a wait, at its next bay's first pick or at its drop-off. A truck takes the whole
bay, way in first, as a cart does.

Every time here is assumed (`config.ServiceTimesConfig.cart_*`); a site's own engineered
standards replace them.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field

import simpy

import config
import facility as fac_mod
import pallet as pallet_mod
from flows import amr as amr_flow
from flows import asrs as asrs_flow
from flows import restock
from sim import CART_CORNER_R, SimContext, Worker

ROLE = "CART_PICKER"
EQUIPMENT = "PICK_CART"


def on() -> bool:
    return config.active().policy.roster.cart_pickers > 0


@dataclass(order=True)
class Carton:
    """One shipping carton's work: lines of an order, waiting on the board by ship-by time."""

    ship_by: int
    seq: int
    lpn: str = field(compare=False)
    order: object = field(compare=False)
    wave_id: str = field(compare=False)
    #: (order line, units of it that go in this carton, where they are picked).
    picks: list = field(compare=False)
    released: int = field(compare=False, default=0)


def _board(ctx: SimContext) -> list[Carton]:
    if not hasattr(ctx, "_cart_board"):
        ctx._cart_board = []
        #: Parts of each order line still to confirm, and how many have been: a line split over
        #: two cartons confirms in parts, as it does at a goods-to-person station.
        ctx._cart_parts_left, ctx._cart_parts_done = {}, {}
        #: Tours queued for a picker and not yet begun.
        ctx._cart_queued = 0
    return ctx._cart_board


def release(ctx: SimContext, *, orders, lines_of: dict, wave_id: str, at: int, pack_line) -> None:
    """A wave's each lines to the board as cartons, and enough tours queued to carry them.

    Stock is committed as the work is released, as any tour commits it, so replenishment
    planned meanwhile sizes against what the carts are about to take.
    """
    from flows.outbound import _stops_for

    board = _board(ctx)
    policy = config.active().policy
    for order in orders:
        lines = lines_of.get(order.id) or []
        if not lines:
            if ctx.trucks is not None:
                ctx.trucks.released_order(order.id, 0)
            continue
        # Cartonized in the order the picker will reach the lines, so a carton's lines lie
        # together on the pick path, as a warehouse system cubes a cart's work.
        stops = amr_flow.pick_sequence(ctx, _stops_for(ctx, lines))
        slot_of = {stop.payload.id: stop for stop in stops}
        content = asrs_flow.cartonize([(stop.payload, stop.payload.qty) for stop in stops], ctx.master.skus, policy.asrs)
        if ctx.trucks is not None:
            # Its truck now knows how many of its cartons this store's order makes.
            ctx.trucks.released_order(order.id, len(content))
        for picks in content:
            for line, qty in picks:
                ctx.allocate(slot_of[line.id].loc_id, line.sku, qty)
                ctx._cart_parts_left[line.id] = ctx._cart_parts_left.get(line.id, 0) + 1
            heapq.heappush(board, Carton(
                order.ship_by, ctx.next_id("CARTJOB"), ctx.lpn("CTN"), order, wave_id,
                [(line, qty, slot_of[line.id].loc_id) for line, qty in picks], at,
            ))
    if ctx.restock is not None:
        # Replenished in layers: a face the released work takes under its minimum needs its
        # min, and one it takes below nothing is hot (`flows/restock.py`).
        for face, sku in sorted({(stop.loc_id, stop.payload.sku) for order in orders for stop in
                                 _stops_for(ctx, lines_of.get(order.id) or [])}):
            ctx.restock.check(face, sku)
    _queue_tours(ctx, at, pack_line)


def idle(ctx: SimContext) -> bool:
    """Whether the pickers have run out of released work: one stands idle and no tour is
    queued for the board."""
    _board(ctx)
    return ctx._cart_queued == 0 and any(
        ctx.pool.is_idle(w) and ctx.disruptions.worker_available(w.id, w.role, w.equipment, ctx.now)
        for w in ctx.pool.of_role(ROLE)
    )


def _load_size(first: Carton) -> int:
    """How many cartons the cart that takes this one first carries.

    A cart whose most urgent carton is Express carries fewer, so its tour is short enough for
    the Express promise: a full cart's tour ran 39 minutes, and with the wait for the wave
    before it and the pallet build after, 42 of 72 Express orders left late however many
    pickers there were. A site releases its hot orders in small batches for the same reason.
    """
    cart = config.active().policy.cart
    return cart.express_positions if first.order.service == "EXPRESS" else cart.positions


def _queue_tours(ctx: SimContext, at: int, pack_line) -> None:
    """Queue as many tours as the board still needs beyond those already waiting for a
    picker. Counted from the board as it stands, so no carton is left on it without a tour
    to take it however the tours before it happened to fill."""
    waiting = sorted(_board(ctx))
    need = i = 0
    while i < len(waiting):
        i += _load_size(waiting[i])
        need += 1
    stations = _stations(ctx)
    for i in range(max(0, need - ctx._cart_queued)):
        ctx._cart_queued += 1
        ctx.task(
            ROLE, at, stations[i % len(stations)],
            lambda picker: _tour(ctx, picker=picker, pack_line=pack_line),
            equipment=EQUIPMENT,
        )


def _stations(ctx: SimContext) -> list[str]:
    return sorted(loc.id for loc in ctx.fac.locations.values() if loc.type == "AMR_STATION")


def _uniform(ctx: SimContext, span: tuple[int, int], key: str) -> int:
    return int(ctx.draw(key).integers(span[0], span[1] + 1))


#: How long a cart that is set up waits at its station for its first bay before it stands
#: aside on its own parking spot to wait there, so the station is never held by a wait.
STATION_WAIT_MS = 30_000


def _point(ctx: SimContext, loc_id: str) -> simpy.Resource:
    """The bay or station as a resource: one unit at a time (`amr._points`)."""
    points, _ = amr_flow._points(ctx)
    return points.setdefault(fac_mod.amr_bay(loc_id), simpy.Resource(ctx.env, capacity=1))


def _way_in(ctx: SimContext, loc_id: str) -> simpy.Resource | None:
    """The second stand of this slot's bay, as a resource, where two carts work a bay; else
    None, and the bay is one point as on a robot run."""
    stand = fac_mod.cart_stand_id(fac_mod.amr_bay(loc_id))
    if stand not in ctx.fac.locations:
        return None
    points, _ = amr_flow._points(ctx)
    return points.setdefault(stand, simpy.Resource(ctx.env, capacity=1))


def _enter(ctx: SimContext, loc_id: str):
    """Claim the way into this slot's bay, where two carts work a bay. A process.

    Every cart and truck claims the way in before the bay's own point, and in that order, so
    no one holds the point while waiting for the way in. Its value is the claim.
    """
    claim = _way_in(ctx, loc_id).request()
    if not claim.triggered:
        yield claim
    return claim


def _release_at(ctx: SimContext, resource: simpy.Resource, claim, at: int):
    """Give up a claim at a given time. A process: a cart gives up the way in as it arrives."""
    if at > ctx.now:
        yield ctx.env.timeout(at - ctx.now)
    resource.release(claim)


def _boxed_in(ctx: SimContext, picker: Worker):
    """A cart at a bay's second stand leaves after the cart at the bay's own point, which
    stands in front of it on the face line. A process step; returns the ms waited."""
    stand = picker.at
    if ctx.fac.locations[stand].type != "CART_STAND":
        return 0
    began = ctx.now
    # The way in is this cart's, so the point ahead is taken by no one new: once the cart
    # on it moves off, the way out is clear.
    ahead = _point(ctx, stand.rpartition("-C2")[0])
    if ahead.count or ahead.queue:
        claim = ahead.request()
        yield claim
        ahead.release(claim)
    return ctx.now - began


def _keeps(ctx: SimContext, picker: Worker, loc_id: str) -> bool:
    """Whether the cart still has the claim on the point it stands at."""
    _, holding = amr_flow._points(ctx)
    return any(point == fac_mod.amr_bay(loc_id) for point, _ in holding.get(picker.id, ()))


def _walk(ctx: SimContext, picker: Worker, to_loc: str, hold_ms: int, refs: dict, claim=None):
    """Walk the cart to ``to_loc``, which it has claimed. A process step.

    Returns (walk event, walk ms, when work there can begin, ms waited for a unit ahead).
    Planning the move frees the point the cart leaves (`amr._points`); the one it reaches is
    its own until it next moves. ``claim`` is None for its own parking spot, which nobody
    else is sent to.
    """
    _, holding = amr_flow._points(ctx)
    src = picker.at
    leg, work, _, queue = yield from ctx.approach(
        to_loc, hold_ms,
        lambda t: ctx.move(src, to_loc, picker.speed, corner_r=CART_CORNER_R, at=t, who=picker),
    )
    if claim is not None:
        holding[picker.id] = [(fac_mod.amr_bay(to_loc), claim)]
    event = ctx.log.emit(
        ts=leg.start,
        type="PICK_MOVE",
        actor_id=picker.id,
        refs=refs,
        from_loc=src,
        to_loc=to_loc,
        dur_ms=leg.dur_ms,
        payload={**leg.motion, "pickType": "EACH", "role": ROLE, "equipment": EQUIPMENT},
    )
    picker.at = to_loc
    picker.free_at = max(picker.free_at, leg.start + leg.dur_ms)
    return event, leg.dur_ms, work, queue


def _to_station(ctx: SimContext, picker: Worker, hold_ms: int, refs: dict):
    """Walk the cart to a station: whichever frees first, the nearest of them.

    A process step returning what `_walk` returns, the station first. The cart waits for a
    station where it stands, with its claim on that point, and goes to the first that frees:
    it never queues behind one station while another stands empty. The last value is the whole
    wait: for a station to free, and for its front once the cart is on its way.
    """
    asked = ctx.now
    station, claim = yield from amr_flow._claim_any(ctx, amr_flow._nearest(ctx, "AMR_STATION", picker.at))
    waited = ctx.now - asked
    event, walk_ms, work, queue = yield from _walk(ctx, picker, station, hold_ms, refs, claim)
    return station, event, walk_ms, work, queue + waited


def _tour(ctx: SimContext, *, picker: Worker, pack_line):
    """One cart tour, set-up to drop-off, as a process."""
    env = ctx.env
    policy = config.active().policy
    times = policy.times
    bound = ctx.now
    board = _board(ctx)
    ctx._cart_queued -= 1
    if ctx.release is not None and len(board) < (_load_size(board[0]) if board else 1):
        # A day released by truck: the released work cannot fill this cart, so the next truck
        # is pulled forward if its route has room (`flows/release.py`).
        ctx.release.starved()
    cartons = [heapq.heappop(board) for _ in range(min(_load_size(board[0]), len(board)))] if board else []
    # A tour that took less than the tours queued for the board allowed for leaves work on it.
    _queue_tours(ctx, ctx.now, pack_line)
    if not cartons:
        # The work this tour was queued for went out on another cart.
        return
    tour = f"CRT{ctx.next_id('CRT'):06d}"
    refs = {"taskId": tour, "waveId": cartons[0].wave_id}

    # 1. Set-up at a station: the one the cart already stands at, if it kept it after its last
    # drop-off, else whichever can take it soonest.
    setup = [_uniform(ctx, times.cart_setup_ms, f"cart-setup:{c.lpn}") for c in cartons]
    walk_event, walk_ms = None, 0
    if ctx.fac.locations[picker.at].type == "AMR_STATION" and _keeps(ctx, picker, picker.at):
        station = picker.at
        t = ctx.face_slot(station, ctx.now, sum(setup))
        waited = t - ctx.now
    else:
        station, walk_event, walk_ms, t, waited = yield from _to_station(ctx, picker, sum(setup), refs)
    picker.free_at = max(picker.free_at, t + sum(setup))
    for i, (carton, ms) in enumerate(zip(cartons, setup)):
        opened = ctx.log.emit(
            ts=t,
            type="CART_SETUP",
            actor_id=picker.id,
            refs={"orderId": carton.order.id, "waveId": carton.wave_id, "lpn": carton.lpn, "taskId": tour},
            from_loc=station,
            to_loc=station,
            dur_ms=ms,
            payload={
                "cartonId": carton.lpn, "kind": "CARTON", "cart": picker.id, "station": station, "slot": i,
                "service": carton.order.service, "lines": len(carton.picks),
                "units": sum(qty for _, qty, _ in carton.picks),
                # Per tour, never cumulative: the first carton carries the cart's wait for a
                # station before set-up began, the rest none.
                "queueMs": waited if i == 0 else 0,
            },
        )
        first = i == 0
        ctx.log.ledger(
            id=f"OPN-{carton.lpn}",
            type="CARTON_OPEN",
            status="DONE",
            operator_id=picker.id,
            equipment_id=EQUIPMENT,
            wave_id=carton.wave_id,
            sku="",
            qty=0,
            lpn=carton.lpn,
            from_loc=station,
            to_loc=station,
            zone=ctx.zone_of(station),
            # The first carton's row carries the walk to the station and any wait for it.
            assigned_ts=bound if first else t,
            start_ts=t,
            end_ts=t + ms,
            travel_ms=walk_ms if first else 0,
            handle_ms=ms,
            event_ids=[e["id"] for e in ((walk_event if first else None), opened) if e is not None],
        )
        t += ms
    if t > ctx.now:
        yield env.timeout(t - ctx.now)

    # 2. The picks, in the order of the module's pick loop and taken a bay at a time: one stop
    # of the cart wherever the loop reaches a bay, however many of its slots the cartons need.
    from routing import Stop

    stops = []
    for i, carton in enumerate(cartons):
        for line, qty, loc_id in carton.picks:
            loc = ctx.fac.locations[loc_id]
            stops.append(Stop(loc_id=loc_id, aisle=loc.aisle, z=loc.pos[2], payload=(i, line, qty)))
    units = [0] * len(cartons)
    #: What is in each carton as it is picked: (sku, units), for its cube and weight.
    held: list[list] = [[] for _ in cartons]
    runs = [
        list(run)
        for _, run in itertools.groupby(amr_flow.pick_sequence(ctx, stops), key=lambda s: fac_mod.amr_bay(s.loc_id))
    ]
    for n, run in enumerate(runs):
        handles = [
            _uniform(ctx, times.cart_pick_ms, f"cart-pick:{line.id}:{cartons[i].lpn}") + times.cart_unit_ms * (qty - 1)
            for i, line, qty in (s.payload for s in run)
        ]
        point = run[0].loc_id
        left = ctx.now
        # The bay is claimed before the cart leaves for it, and waited for where the cart
        # stands. Set up at a station, it waits there only a little: the station is wanted
        # by the carts coming back, so it stands aside on its own parking spot to wait.
        way_in = _way_in(ctx, point)
        if way_in is None:
            claim = _point(ctx, point).request()
        else:
            # Two carts a bay: a cart boxed in at a second stand waits for the one ahead to
            # move off, and then claims the way into its next bay.
            yield from _boxed_in(ctx, picker)
            claim = env.process(_enter(ctx, point))
        aside = None
        if n == 0 and not claim.triggered:
            yield claim | env.timeout(STATION_WAIT_MS)
            if not claim.triggered:
                aside, _, parked, _ = yield from _walk(ctx, picker, ctx.charge_bays[picker.id], 0, refs)
                # It is on its spot before it leaves it again, whenever the bay frees.
                if parked > ctx.now:
                    yield env.timeout(parked - ctx.now)
        if not claim.triggered:
            yield claim
        waited = ctx.now - left
        stand, entry = point, None
        if way_in is not None:
            # The way in is this cart's: on to the bay's own point if no cart is on it, else
            # it picks from the second stand.
            entry, ahead = claim.value, _point(ctx, point)
            if ahead.count == 0 and not ahead.queue:
                claim = ahead.request()
            else:
                stand, claim, entry = fac_mod.cart_stand_id(fac_mod.amr_bay(point)), entry, None
        walk_event, walk_ms, t, queue = yield from _walk(ctx, picker, stand, sum(handles), refs, claim)
        if entry is not None:
            # Driven through, the way in is free again once the cart is on the point ahead.
            env.process(_release_at(ctx, way_in, entry, walk_event["ts"] + walk_event["durMs"]))
        picker.free_at = max(picker.free_at, t + sum(handles))
        walks = [e for e in (aside, walk_event) if e is not None]
        walk_ms = sum(e["durMs"] for e in walks)
        # Waiting for the bay, less the walk aside, which is booked as travel.
        queue += max(0, waited - (aside["durMs"] if aside is not None else 0))
        for k, (stop, handle) in enumerate(zip(run, handles)):
            i, line, want = stop.payload
            carton, first = cartons[i], k == 0
            confirm = t + handle
            ctx.allocate(stop.loc_id, line.sku, -want)
            # A short is accepted: the slot gives what it holds now, never stock still on its way.
            qty = max(0, min(
                want, ctx.on_hand_at(stop.loc_id, line.sku, confirm), ctx.on_hand_final(stop.loc_id, line.sku),
            ))
            if qty > 0:
                ctx.take(stop.loc_id, line.sku, qty, confirm)
            units[i] += qty
            held[i].append((line.sku, qty))
            exception = "SHORT_PICK" if qty < want else None
            part = ctx._cart_parts_done.get(line.id, 0)
            ctx._cart_parts_done[line.id] = part + 1
            last = part + 1 == ctx._cart_parts_left[line.id]
            task = f"PCK-{line.id}" if part == 0 else f"PCK-{line.id}.{part}"
            confirm_event = ctx.log.emit(
                ts=confirm,
                type="PICK_CONFIRM",
                actor_id=picker.id,
                refs={
                    "orderId": carton.order.id,
                    "orderLineId": line.id,
                    "waveId": carton.wave_id,
                    "sku": line.sku,
                    "lpn": carton.lpn,
                    "taskId": task,
                },
                from_loc=stop.loc_id,
                payload={
                    "qty": qty,
                    "pickType": "EACH",
                    "service": carton.order.service,
                    "cart": picker.id,
                    "slot": i,
                    # Per stop, never cumulative (see `outbound._walk_tour`): the first pick at
                    # a bay carries the walk to it and the wait for it, the rest none.
                    "travelMs": walk_ms if first else 0,
                    "handleMs": handle,
                    "queueMs": queue if first else 0,
                    "waitMs": 0,
                    "exception": exception,
                    # On a day of cycle stock, why the slot was short.
                    **({"cause": restock.short_cause(ctx, line.sku, stop.loc_id, confirm)} if exception and restock.on() else {}),
                    # A line split over two cartons confirms in parts.
                    **({} if last else {"part": True}),
                },
            )
            ctx.log.ledger(
                id=task,
                type="PICK",
                status="SHORT" if exception else "DONE",
                operator_id=picker.id,
                equipment_id=EQUIPMENT,
                wave_id=carton.wave_id,
                sku=line.sku,
                qty=qty,
                order_line_id=line.id,
                lpn=carton.lpn,
                from_loc=stop.loc_id,
                to_loc=carton.lpn,
                zone=ctx.zone_of(stop.loc_id),
                assigned_ts=left if first else t,
                start_ts=t,
                end_ts=confirm,
                travel_ms=walk_ms if first else 0,
                handle_ms=handle,
                pick_type="EACH",
                exception=exception,
                event_ids=[e["id"] for e in (walks if first else [])] + [confirm_event["id"]],
            )
            t = confirm
        if t > ctx.now:
            yield env.timeout(t - ctx.now)

    # 3. Drop-off at a station: each carton closed and set on the belt in one motion
    # (CARTONIZE), to ride it over the main aisle to the sorter (CONVEY) and roll down its
    # destination's lane to the palletizer (`amr._build`). A carton every line of which came up
    # short has nothing in it to ship, and is set aside.
    full = [i for i in range(len(cartons)) if units[i] > 0]
    if ctx.trucks is not None:
        # A carton set aside empty will not go on its truck.
        for i in range(len(cartons)):
            if units[i] <= 0:
                ctx.trucks.set_aside(cartons[i].order.id)
    drop = {i: _uniform(ctx, times.cart_drop_ms, f"cart-drop:{cartons[i].lpn}") for i in full}
    left = ctx.now
    boxed = yield from _boxed_in(ctx, picker)
    station, walk_event, walk_ms, t, waited = yield from _to_station(ctx, picker, sum(drop.values()), refs)
    waited += boxed
    picker.free_at = max(picker.free_at, t + sum(drop.values()))
    dropped = ctx.log.emit(
        ts=t,
        type="CART_DROPOFF",
        actor_id=picker.id,
        refs=refs,
        from_loc=station,
        to_loc=station,
        payload={
            "cart": picker.id, "station": station, "handleMs": sum(drop.values()),
            # The cart's wait for a station before its drop-off began, once a tour.
            "queueMs": waited,
            "cartons": [
                {"lpn": c.lpn, "orderId": c.order.id, "slot": i, "service": c.order.service, "qty": units[i]}
                for i, c in enumerate(cartons)
            ],
        },
    )
    speed = policy.physics.conveyor_speed
    for n, i in enumerate(full):
        carton, ms = cartons[i], drop[i]
        off = t + ms
        carton_refs = {"orderId": carton.order.id, "waveId": carton.wave_id, "lpn": carton.lpn}
        closed = ctx.log.emit(
            ts=off,
            type="CARTONIZE",
            actor_id=picker.id,
            refs=carton_refs,
            to_loc=station,
            payload={
                "cartonId": carton.lpn, "cartonDims": asrs_flow.CARTON_DIMS, "kind": "CARTON",
                "service": carton.order.service, "qty": units[i], "cart": picker.id, "slot": i,
            },
        )
        k, lane, pallet = amr_flow._sorter(ctx, carton.order)
        path = amr_flow.belt_ride(station, lane, ctx)
        ride_ms = int(round(amr_flow._length(path) / speed * 1000))
        ctx.log.emit(
            ts=off,
            type="CONVEY",
            actor_id=carton.lpn,
            refs=carton_refs,
            from_loc=station,
            to_loc=pallet.loc_id,
            dur_ms=ride_ms,
            payload={"path": path, "kind": "CARTON", "service": carton.order.service, "qty": units[i]},
        )
        litres, kg = pallet_mod.contents(ctx.master.skus, held[i])
        ctx.tasks.append(env.process(amr_flow._build(
            ctx, k=k, lane=lane, pallet=pallet, carton={"lpn": carton.lpn}, job=carton, units=units[i],
            kg=kg, litres=pallet_mod.carton_cube(litres),
            arrive=off + ride_ms, palletize=pack_line.palletize,
        )))
        first = n == 0
        ctx.log.ledger(
            id=f"CLS-{carton.lpn}",
            type="CARTON_CLOSE",
            status="DONE",
            operator_id=picker.id,
            equipment_id=EQUIPMENT,
            wave_id=carton.wave_id,
            sku="",
            qty=units[i],
            lpn=carton.lpn,
            from_loc=station,
            to_loc=pallet.loc_id,
            zone=ctx.zone_of(station),
            # The first carton's row carries the walk back to the station and any wait for it.
            assigned_ts=left if first else t,
            start_ts=t,
            end_ts=off,
            travel_ms=walk_ms if first else 0,
            handle_ms=ms,
            event_ids=[e["id"] for e in ((walk_event, dropped) if first else ()) if e is not None] + [closed["id"]],
        )
        t = off
    if t > ctx.now:
        yield env.timeout(t - ctx.now)
    if ctx.release is not None and ctx._cart_queued == 0:
        # The picker frees with no tour queued for it: the next truck is pulled forward.
        ctx.release.starved()
    # The cart stays at the station, which stays its own until it moves off: its next cartons
    # are set up where it stands, and with none waiting it goes to its parking spot
    # (`flows/equipment.py::unit`).
