"""Replenishment — reserve down to the forward pick faces.

Fired by the slotting minimums, not by a script: when a wave's planned demand for a face
exceeds what the face holds, a reach truck brings a pallet down from the rack reserve
directly above it, or from bulk when the rack position is dry. That ordering is why the
twin can show "reserve ran out" as a real state.

Replens run ahead of the wave they serve, which is both what a WMS does and what keeps
inventory non-negative at every instant of the replay: the face is stocked before the
first picker reaches it.
"""

from __future__ import annotations

import simpy

import config
import facility as fac_mod
from flows import amr as amr_flow
from sim import SimContext, Worker

#: Pick faces a replenishment fills case by case.
SLOT_FACES = frozenset({"EACH_PICK", "CASE_PICK", "SHELF_SLOT", "AMR_SLOT"})

#: How far ahead of a wave release the WMS fires its replenishment run.
REPLEN_LEAD_MS = 6 * 60_000


def sources_for(ctx: SimContext, sku: str, face_id: str, ts: int) -> list[str]:
    """Where a face can be replenished from, nearest tier first.

    Rack reserve above the face is the designed source; bulk is the fallback when that
    is dry. Both are real inventory — nothing is conjured.
    """
    slot = ctx.master.slots.get(face_id)
    out: list[str] = []
    if slot:
        out.extend(rid for rid in slot.reserve_ids if ctx.on_hand_final(rid, sku) > 0)
    out.extend(bid for bid in ctx.master.bulk_of_sku.get(sku, []) if ctx.on_hand_final(bid, sku) > 0)
    return out


def _claim_bays(ctx: SimContext, face_id: str):
    """A truck's bays, claimed in turn with the units that stop at them. A process step.

    As on a robot run (`flows/amr.py::claim_bays`), except where two carts work a bay (the cart
    building): there each bay's way in, its second cart stand, is claimed before the bay's own
    point, as a cart claims them, so the truck takes the whole bay and no cart and truck each
    hold half of one waiting for the other.
    """
    if fac_mod.cart_stand_id(fac_mod.amr_bay(face_id)) not in ctx.fac.locations:
        return (yield from amr_flow.claim_bays(ctx, face_id))
    points, _ = amr_flow._points(ctx)
    out = []
    for bay in amr_flow.truck_bays(face_id):
        for point in (fac_mod.cart_stand_id(bay), bay):
            if point != bay and point not in ctx.fac.locations:
                continue
            claim = points.setdefault(point, simpy.Resource(ctx.env, capacity=1)).request()
            if not claim.triggered:
                yield claim
            out.append((point, claim))
    return out


def replenish(
    ctx: SimContext,
    *,
    face_id: str,
    sku: str,
    needed: int,
    wave_id: str | None,
    ready: simpy.Event,
):
    """Top a face up to cover ``needed`` units, as a process.

    Fires ``ready`` with the time the face has its stock, the moment that time is known:
    when the last run needed books its drop at the face. A face left short (no source has
    stock) fires it with the time the process gave up, and the pick that follows becomes a
    short pick rather than a silent over-draw. Rare by construction — opening stock and
    inbound receipts are sized to cover the window.
    """
    shortfall = needed - ctx.on_hand_final(face_id, sku)
    done_at = ctx.now

    for source in sources_for(ctx, sku, face_id, ctx.now):
        if shortfall <= 0:
            break
        want = shortfall

        def booked(confirm: int, qty: int, want: int = want) -> None:
            if qty >= want and not ready.triggered:
                ready.succeed(confirm)

        confirm, moved = yield ctx.task(
            "REPLEN",
            ctx.now,
            source,
            lambda worker, source=source, want=want, booked=booked: _run(
                ctx, worker=worker, source=source, face_id=face_id, sku=sku, want=want,
                wave_id=wave_id, booked=booked,
            ),
        )
        if moved > 0:
            done_at = max(done_at, confirm)
            shortfall -= moved

    if not ready.triggered:
        ready.succeed(done_at)


def _run(
    ctx: SimContext,
    *,
    worker: Worker,
    source: str,
    face_id: str,
    sku: str,
    want: int,
    wave_id: str | None,
    booked,
    trigger: str | None = None,
):
    """One replen task: travel, lift, carry to the face, drop. Returns ``(confirm, qty)``.

    ``trigger`` is the layer that raised it on a day replenished in layers
    (`flows/restock.py`): hot, demand, min or topoff. It rides the confirm; None leaves the
    events as they were.

    The pallet is sized and allocated the moment a truck takes the task, so two runs bound
    close together cannot both claim it; each leg is planned when it starts.
    """
    qty = min(want, ctx.on_hand_final(source, sku))
    if qty <= 0:
        return ctx.now, 0
    ctx.allocate(source, sku, qty)

    source_level = ctx.fac.locations[source].level or 0
    hoist = ctx.hoist_ms(source_level)
    # Pulling a pallet off level N takes at least the mast run up and back down.
    times = config.active().policy.times
    lift_ms = max(ctx.replen_ms(f"replen-lift:{wave_id}:{face_id}:{source}") // 2, 2 * hoist + times.rack_handling_ms)
    # Queue for the reserve bay where the truck already stands, not on top of whoever is
    # there; parking through a long wait is the unit process's business, not this one's.
    here = worker.at
    to_source, at_source, _, _ = yield from ctx.approach(
        source, lift_ms, lambda at: ctx.move(here, source, worker.speed, at=at, who=worker)
    )
    start = to_source.start
    move_start = at_source + lift_ms

    task_id = f"RPL-{ctx.next_id('RPL'):06d}"
    pallet = ctx.lpn("PLT")

    assign_event = ctx.log.emit(
        ts=start,
        type="REPLEN_ASSIGN",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "waveId": wave_id, "lpn": pallet},
        from_loc=worker.at,
        to_loc=source,
        dur_ms=to_source.dur_ms,
        payload={
            **to_source.motion,
            "qty": qty,
            "equipment": worker.equipment,
            "level": source_level,
            "hoistMs": hoist,
            "downAt": move_start - hoist,
        },
    )
    worker.at = source
    worker.free_at = move_start
    yield ctx.env.timeout(move_start - ctx.now)

    # Pull the pallet down from its level, then carry it to the face. A bay in a robot pick
    # module is taken in turn with the robots: the truck waits here, at the reserve
    # it lifted from, until no robot stands at the bay or is on its way to it.
    drop_ms = ctx.replen_ms(f"replen-drop:{wave_id}:{face_id}:{source}") // 2
    # A pick face stands on the floor. A decant station's remainder handed back to reserve
    # goes to a rack position, which may be raised: the drop then holds the mast's
    # run up and back down, as a putaway's does.
    face_level = ctx.fac.locations[face_id].level or 0
    face_hoist = ctx.hoist_ms(face_level) if face_level > 0 else 0
    if face_level > 0:
        drop_ms = max(drop_ms, 2 * face_hoist + times.rack_handling_ms)
    elif times.slot_stop_ms > 0 and ctx.fac.locations[face_id].type in SLOT_FACES:
        # Cases into a pick slot: the stop and each case.
        drop_ms = times.slot_stop_ms + -(-qty // ctx.master.skus[sku].units_per_case) * times.slot_case_ms
    robot_bay = ctx.is_robot_bay(face_id)
    claims = (yield from _claim_bays(ctx, face_id)) if robot_bay else []
    to_face, at_face, _, _ = yield from ctx.approach(
        face_id, drop_ms, lambda at: ctx.move(source, face_id, worker.speed, at=at, who=worker)
    )
    if robot_bay:
        amr_flow.hold_bays(ctx, worker.id, claims)
    move_start = to_face.start
    confirm = at_face + drop_ms
    booked(confirm, qty)
    move_event = ctx.log.emit(
        ts=move_start,
        type="REPLEN_MOVE",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "waveId": wave_id, "lpn": pallet},
        from_loc=source,
        to_loc=face_id,
        dur_ms=to_face.dur_ms,
        payload={
            **to_face.motion, "qty": qty, "equipment": worker.equipment,
            **({"level": face_level, "hoistMs": face_hoist, "downAt": confirm - face_hoist} if face_level > 0 else {}),
        },
    )

    ctx.allocate(source, sku, -qty)
    ctx.take(source, sku, qty, move_start)
    ctx.put(face_id, sku, qty, confirm)

    confirm_event = ctx.log.emit(
        ts=confirm,
        type="REPLEN_CONFIRM",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "waveId": wave_id, "lpn": pallet},
        from_loc=source,
        to_loc=face_id,
        payload={
            "qty": qty,
            "travelMs": to_source.dur_ms + to_face.dur_ms,
            "handleMs": lift_ms + drop_ms,
            "equipment": worker.equipment,
            **({"trigger": trigger} if trigger is not None else {}),
        },
    )

    ctx.log.ledger(
        id=task_id,
        type="REPLEN",
        status="DONE",
        operator_id=worker.id,
        equipment_id=worker.equipment,
        wave_id=wave_id,
        sku=sku,
        qty=qty,
        lpn=pallet,
        from_loc=source,
        to_loc=face_id,
        zone=ctx.zone_of(face_id),
        assigned_ts=start,
        start_ts=start,
        end_ts=confirm,
        travel_ms=to_source.dur_ms + to_face.dur_ms,
        handle_ms=lift_ms + drop_ms,
        event_ids=[assign_event["id"], move_event["id"], confirm_event["id"]],
    )

    worker.at = face_id
    worker.free_at = confirm
    if robot_bay:
        yield from _clear_robot_bay(ctx, worker, face_id, confirm)
    return confirm, qty


def _clear_robot_bay(ctx: SimContext, worker: Worker, face_id: str, at: int):
    """Off a robot bay as soon as the drop is done, to the truck's own charge bay.

    A truck stays where its last task ended until the next one, and at a robot bay that held
    the bay from the robots behind it for as long as the truck had nothing to do: robots sent
    to it waited ten minutes on a truck parked there and drove into it. Its own charge bay is
    the one place no other unit can be waiting for: sent back to the reserve it lifted from,
    it waited for the next truck, which stood there waiting for the bay the first one held.
    """
    home = ctx.charge_bays.get(worker.id)
    if home is None:
        return
    if at > ctx.now:
        yield ctx.env.timeout(at - ctx.now)
    move = yield from ctx.go(lambda t: ctx.move(face_id, home, worker.speed, at=t, who=worker))
    ctx.log.emit(
        ts=move.start,
        type="EQUIPMENT_PARK",
        actor_id=worker.id,
        refs={},
        from_loc=face_id,
        to_loc=home,
        dur_ms=move.dur_ms,
        payload={**move.motion, "equipment": worker.equipment},
    )
    worker.at = home
    worker.free_at = max(worker.free_at, move.start + move.dur_ms)
