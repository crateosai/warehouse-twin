"""Inbound — unload, receipt and directed putaway.

Freight becomes on-hand at a receiving spot when it is scanned, and only then can it be
put away; nothing may be picked that was not first received and put away. That chain is
the causal spine the app's conservation check walks.

Putaway is *directed*: each received pallet is given a destination before the truck moves,
chosen by where its SKU actually belongs — the rack reserve above that SKU's forward face,
or its bulk block. Equipment follows from the destination's level, which is what makes the
reach truck versus forklift distinction legible in the scene.
"""

from __future__ import annotations

import config
from demand import Asn
from sim import SimContext, Worker

#: Speed a pallet is dragged off the trailer to its receiving spot.
_UNLOAD_SPEED = 1.5


def unload_and_putaway(
    ctx: SimContext,
    *,
    asn: Asn,
    door_id: str,
    docked_at: int,
):
    """Run one trailer's freight from door to reserve, as a process step.

    A receiver is bound when the trailer docks; each pallet is broken
    off and scanned at its own instant, and each putaway queues as its pallet lands.
    Returns the unload-complete time.
    """
    unloaded = yield ctx.task(
        "RECEIVER",
        docked_at,
        door_id,
        lambda receiver: _unload(ctx, receiver=receiver, asn=asn, door_id=door_id),
    )
    return unloaded


def _unload(ctx: SimContext, *, receiver: Worker, asn: Asn, door_id: str):
    receiving_spots = _receiving_spots(ctx, door_id)
    bound_at = ctx.now

    approach = ctx.travel(receiver, door_id, at=bound_at)
    start_event = ctx.log.emit(
        ts=bound_at,
        type="UNLOAD_START",
        actor_id=receiver.id,
        refs={"trailerId": asn.trailer_id, "asnId": asn.id},
        from_loc=receiver.at,
        to_loc=door_id,
        dur_ms=approach.dur_ms,
        payload={"path": approach.path, "doorId": door_id},
    )
    now = bound_at + approach.dur_ms
    receiving_complete = now
    receiver.at = door_id
    receiver.free_at = now

    # The receiver's walk to the door is worked time and belongs to the first pallet they
    # break off. Charging it to nobody is how a receiver's shift came to be entirely absent
    # from the labour ledger.
    pending_travel = approach.dur_ms
    pending_events = [start_event["id"]]
    pending_assigned = bound_at

    pallet_no = 0
    #: Under ``putaway_to: free`` every pallet is given its place before it is scanned in, and
    #: one with nowhere to go stays on the trailer: refused, with the reason (`_free_place`).
    free = config.active().policy.putaway_to == "free"
    times = config.active().policy.times
    refused: list[dict] = []
    #: Pallets refused, full and mixed: a mixed pallet's refusal says so once a lot.
    refused_pallets = 0
    for line in asn.lines:
        if line.kind == "CASE":
            # Cases, on mixed pallets of their own, after the full pallets (below).
            continue
        for _ in range(line.pallets):
            spot = receiving_spots[pallet_no % len(receiving_spots)]
            pallet_no += 1
            destination = None
            if free:
                destination, reason = _free_place(ctx, line.sku)
                if destination is None:
                    refused.append({"sku": line.sku, "qty": line.units_per_pallet, "reason": reason})
                    refused_pallets += 1
                    continue

            assigned = pending_assigned if pending_events else now
            # How long a receiver takes to bring one pallet off the trailer, check and scan it.
            lo, hi = times.receipt_pallet_ms
            scan_at = now + int(ctx.draw(f"scan:{asn.id}:{pallet_no}").uniform(lo, hi))
            receiver.free_at = scan_at
            yield ctx.env.timeout(scan_at - ctx.now)
            now = scan_at

            pallet = ctx.lpn("PLT")

            # The pallet is a visible unit load from the moment it comes off the trailer:
            # it travels to its receiving spot, sits there, and is only then taken away.
            # Without this move it materialised at the spot the instant it was scanned,
            # which on screen read as forklifts pulling freight straight out of the truck.
            to_spot = ctx.move(door_id, spot, _UNLOAD_SPEED)
            landed = scan_at + to_spot.dur_ms
            receiving_complete = max(receiving_complete, landed)
            ctx.put(spot, line.sku, line.units_per_pallet, landed)

            scan_event = ctx.log.emit(
                ts=scan_at,
                type="RECEIPT_SCAN",
                actor_id=pallet,
                refs={"trailerId": asn.trailer_id, "asnId": asn.id, "sku": line.sku, "lpn": pallet},
                from_loc=door_id,
                to_loc=spot,
                dur_ms=to_spot.dur_ms,
                payload={
                    "path": to_spot.path,
                    "kind": "PALLET",
                    "qty": line.units_per_pallet,
                    "doorId": door_id,
                    "receiverId": receiver.id,
                },
            )

            # One task per pallet broken off the trailer: the receiver books the hand
            # time, and the pallet's run to its receiving spot is the task's travel.
            ctx.log.ledger(
                id=f"UNL-{pallet}",
                type="UNLOAD",
                status="DONE",
                operator_id=receiver.id,
                equipment_id=receiver.equipment,
                sku=line.sku,
                qty=line.units_per_pallet,
                lpn=pallet,
                from_loc=door_id,
                to_loc=spot,
                zone=ctx.zone_of(spot),
                assigned_ts=assigned,
                start_ts=scan_at,
                end_ts=landed,
                travel_ms=pending_travel + to_spot.dur_ms,
                handle_ms=scan_at - assigned - pending_travel,
                event_ids=pending_events + [scan_event["id"]],
            )
            pending_travel = 0
            pending_events = []
            pending_assigned = now

            _putaway(
                ctx,
                sku=line.sku,
                qty=line.units_per_pallet,
                pallet=pallet,
                from_loc=spot,
                at=landed,
                asn_id=asn.id,
                key=f"{asn.id}:{pallet_no}",
                destination=destination,
            )

    # Cases (a day of cycle stock): each SKU's lot is broken out and scanned in onto a mixed
    # pallet, and a pallet full or the last goes on as one: to its lots' slots, or to decant.
    case_lines = [line for line in asn.lines if line.kind == "CASE"]
    if case_lines:
        from flows import restock

        for group in _mixed_pallets(ctx, case_lines):
            spot = receiving_spots[pallet_no % len(receiving_spots)]
            pallet_no += 1
            if not ctx.pool.of_role("PUTAWAY"):
                # Nothing can take the pallet to a slot or to decant: it stays on the trailer,
                # refused with the reason, as a full pallet is.
                refused += [{"sku": line.sku, "qty": line.units_per_pallet, "reason": REFUSED_NO_TRUCK} for line in group]
                refused_pallets += 1
                continue
            lots = []
            landed = now
            for line in group:
                assigned = pending_assigned if pending_events else now
                # A lot: its check and scan, and each case off the trailer floor onto the pallet.
                cases = -(-line.units_per_pallet // ctx.master.skus[line.sku].units_per_case)
                lo, hi = times.receipt_lot_ms
                scan_at = now + int(ctx.draw(f"scan:{asn.id}:{pallet_no}:{line.sku}").uniform(lo, hi)) + cases * times.receipt_case_ms
                receiver.free_at = scan_at
                yield ctx.env.timeout(scan_at - ctx.now)
                now = scan_at
                lot = restock.Lot(sku=line.sku, qty=line.units_per_pallet, lpn=ctx.lpn("CS"), asn_id=asn.id)
                to_spot = ctx.move(door_id, spot, _UNLOAD_SPEED)
                landed = max(landed, scan_at + to_spot.dur_ms)
                receiving_complete = max(receiving_complete, landed)
                ctx.put(spot, line.sku, lot.qty, scan_at + to_spot.dur_ms)
                scan_event = ctx.log.emit(
                    ts=scan_at,
                    type="RECEIPT_SCAN",
                    actor_id=lot.lpn,
                    refs={"trailerId": asn.trailer_id, "asnId": asn.id, "sku": line.sku, "lpn": lot.lpn},
                    from_loc=door_id,
                    to_loc=spot,
                    dur_ms=to_spot.dur_ms,
                    payload={
                        "path": to_spot.path,
                        "kind": "CASE",
                        "qty": lot.qty,
                        "cases": cases,
                        "doorId": door_id,
                        "receiverId": receiver.id,
                    },
                )
                ctx.log.ledger(
                    id=f"UNL-{lot.lpn}",
                    type="UNLOAD",
                    status="DONE",
                    operator_id=receiver.id,
                    equipment_id=receiver.equipment,
                    sku=line.sku,
                    qty=lot.qty,
                    lpn=lot.lpn,
                    from_loc=door_id,
                    to_loc=spot,
                    zone=ctx.zone_of(spot),
                    assigned_ts=assigned,
                    start_ts=scan_at,
                    end_ts=scan_at + to_spot.dur_ms,
                    travel_ms=pending_travel + to_spot.dur_ms,
                    handle_ms=scan_at - assigned - pending_travel,
                    event_ids=pending_events + [scan_event["id"]],
                )
                pending_travel = 0
                pending_events = []
                pending_assigned = now
                lots.append(lot)
            restock.receive(ctx, spot, lots, landed)

    if ctx.shifts is not None and receiving_complete > now:
        receiver.free_at = receiving_complete
        yield ctx.env.timeout(receiving_complete - ctx.now)
        now = receiving_complete
    receiver.free_at = now
    end_event = ctx.log.emit(
        ts=now,
        type="UNLOAD_END",
        actor_id=receiver.id,
        refs={"trailerId": asn.trailer_id, "asnId": asn.id},
        payload={
            "doorId": door_id,
            "pallets": pallet_no - refused_pallets,
            # Only where a pallet was refused, so a day that refuses none is unchanged.
            **({"refused": refused} if refused else {}),
        },
    )
    if pending_events and refused:
        # Every pallet on the trailer was refused, so no pallet's row took the receiver's walk
        # to the door. It is still worked time, booked on a row of its own.
        ctx.log.ledger(
            id=f"UNL-{asn.trailer_id}",
            type="UNLOAD",
            status="DONE",
            operator_id=receiver.id,
            equipment_id=receiver.equipment,
            sku="",
            qty=0,
            from_loc=door_id,
            to_loc=door_id,
            zone=ctx.zone_of(door_id),
            assigned_ts=pending_assigned,
            start_ts=now,
            end_ts=now,
            travel_ms=pending_travel,
            handle_ms=0,
            event_ids=pending_events + [end_event["id"]],
        )
    return now


def _mixed_pallets(ctx: SimContext, lines: list) -> list[list]:
    """A trailer's case lots on mixed pallets: in the order of the slots they go to, up to
    ``world.demand.case_pallet_cases`` cases a pallet; a lot bigger than that is a pallet of its
    own."""
    cap = config.active().world.demand.case_pallet_cases
    skus = ctx.master.skus

    def where(line):
        slot = ctx.master.slot_of_sku.get(line.sku)
        return (slot.face_id if slot is not None else "", line.sku)

    out: list[list] = []
    cases = 0
    for line in sorted(lines, key=where):
        n = -(-line.units_per_pallet // skus[line.sku].units_per_case)
        if out and cases + n <= cap:
            out[-1].append(line)
            cases += n
        else:
            out.append([line])
            cases = n
    return out


def _receiving_spots(ctx: SimContext, door_id: str) -> list[str]:
    """Receiving spots nearest this door, so freight lands where it was unloaded."""
    spots = [loc for loc in ctx.fac.locations.values() if loc.type == "RECEIVING"]
    door = ctx.fac.locations[door_id]
    spots.sort(key=lambda loc: (abs(loc.pos[0] - door.pos[0]), loc.id))
    return [loc.id for loc in spots[:8]]


def putaway_destination(ctx: SimContext, sku: str, ts: int) -> str | None:
    """Where this SKU belongs: reserve above its forward face, else its bulk block.

    Velocity-based by construction — a SKU's slot is where slotting already decided it
    lives, so putaway restocks the position that feeds picking rather than a random hole.
    """
    slot = ctx.master.slot_of_sku.get(sku)
    if slot:
        empty = [rid for rid in slot.reserve_ids if ctx.on_hand_at(rid, sku, ts) == 0]
        if empty:
            return empty[0]
        if slot.reserve_ids:
            return slot.reserve_ids[-1]
    blocks = ctx.master.bulk_of_sku.get(sku)
    return blocks[0] if blocks else None


#: Why a pallet is refused at receipt under ``putaway_to: free`` (`_free_place`).
REFUSED_NO_PLACE = "no empty reserve position a putaway truck can reach"
REFUSED_NO_TRUCK = "no putaway truck on the roster"


def _free_place(ctx: SimContext, sku: str) -> tuple[str | None, str | None]:
    """Where a received pallet of this SKU goes under ``putaway_to: free``, and the place
    claimed for it; or None and why there is nowhere.

    A place is empty: nothing stands in it now and nothing is booked into it later, and no
    pallet already on its way has it. One of the SKU's own slot's reserve positions first, as
    under ``slot``; else the free rack reserve position nearest the slot, which joins the
    slot's reserve so replenishment draws on it; else, for a SKU with no slot, its bulk block.
    A free position is one that held nothing as the day opened and is no slot's reserve, and
    once given to a SKU it is that SKU's for the rest of the day.

    Under ``slot`` a pallet with no reserve and no bulk stood on the receiving spot for the
    rest of the day, and one whose reserve was full was put into a position already holding a
    pallet: in the cart-pick building every received pallet did one or the other.
    """
    trucks = ctx.pool.of_role("PUTAWAY")
    if not trucks:
        return None, REFUSED_NO_TRUCK
    reach = max(w.max_level for w in trucks)
    claimed = _claimed(ctx)

    def reachable(rid: str) -> bool:
        return (ctx.fac.locations[rid].level or 0) <= reach

    def empty(rid: str) -> bool:
        return rid not in claimed and ctx.on_hand_at(rid, sku, ctx.now) == 0 and ctx.on_hand_final(rid, sku) == 0

    slot = ctx.master.slot_of_sku.get(sku)
    if slot is None:
        blocks = ctx.master.bulk_of_sku.get(sku)
        if blocks and reachable(blocks[0]):
            return blocks[0], None
        return None, REFUSED_NO_PLACE
    own = next((rid for rid in slot.reserve_ids if reachable(rid) and empty(rid)), None)
    if own is not None:
        claimed.add(own)
        return own, None
    if not hasattr(ctx, "_putaway_free"):
        # Free: no stock as the day opens and no slot's reserve, so no other SKU waits for it.
        held = {key.partition("|")[0] for key, units in ctx.master.inventory.items() if units > 0}
        held |= {rid for each in ctx.master.slots.values() for rid in each.reserve_ids}
        ctx._putaway_free = sorted(
            loc.id for loc in ctx.fac.locations.values()
            if loc.type == "RACK_RESERVE" and loc.id not in held and reachable(loc.id)
        )
    free: list[str] = ctx._putaway_free
    if not free:
        return None, REFUSED_NO_PLACE
    face = ctx.fac.locations[slot.face_id].pos
    nearest = min(free, key=lambda rid: (
        abs(ctx.fac.locations[rid].pos[0] - face[0]) + abs(ctx.fac.locations[rid].pos[2] - face[2]), rid,
    ))
    free.remove(nearest)
    claimed.add(nearest)
    slot.reserve_ids.append(nearest)
    return nearest, None


def _claimed(ctx: SimContext) -> set[str]:
    """Places given to a pallet that is still on its way to them (`_free_place`)."""
    if not hasattr(ctx, "_putaway_claimed"):
        ctx._putaway_claimed = set()
    return ctx._putaway_claimed


def _putaway(
    ctx: SimContext,
    *,
    sku: str,
    qty: int,
    pallet: str,
    from_loc: str,
    at: int,
    asn_id: str,
    key: str,
    destination: str | None = None,
) -> None:
    if destination is None:
        destination = putaway_destination(ctx, sku, at)
    if destination is None:
        return

    level = ctx.fac.locations[destination].level or 0
    # Only equipment that can reach the level may take the task.
    candidates = [w for w in ctx.pool.of_role("PUTAWAY") if w.max_level >= level]
    if not candidates:
        return
    ctx.task(
        "PUTAWAY",
        at,
        from_loc,
        lambda worker: _run_putaway(
            ctx, worker=worker, sku=sku, qty=qty, pallet=pallet, from_loc=from_loc, at=at,
            asn_id=asn_id, key=key, destination=destination, level=level,
        ),
    )


def _run_putaway(
    ctx: SimContext,
    *,
    worker: Worker,
    sku: str,
    qty: int,
    pallet: str,
    from_loc: str,
    at: int,
    asn_id: str,
    key: str,
    destination: str,
    level: int,
) -> None:
    task_id = f"PUT-{ctx.next_id('PUT'):06d}"
    # Queue for the receiving spot where the truck stands: one machine works a spot at a
    # time, and the wait happens at the previous stand point, not on top of whoever is there.
    pick_up = ctx.putaway_ms(f"putaway-lift:{key}") // 2
    here = worker.at
    to_pallet, at_pallet, _, _ = yield from ctx.approach(
        from_loc, pick_up, lambda t: ctx.move(here, from_loc, worker.speed, at=t, who=worker)
    )
    start = to_pallet.start
    assign_event = ctx.log.emit(
        ts=start,
        type="PUTAWAY_ASSIGN",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "lpn": pallet, "asnId": asn_id},
        from_loc=worker.at,
        to_loc=from_loc,
        dur_ms=to_pallet.dur_ms,
        payload={**to_pallet.motion, "qty": qty, "equipment": worker.equipment},
    )
    worker.at = from_loc
    worker.free_at = at_pallet + pick_up
    yield ctx.env.timeout(at_pallet + pick_up - ctx.now)
    # Same rule at the destination bay: leave the spot so arrival meets the bay's slot.
    # The placing window physically contains the mast run: up with the pallet, set it,
    # and back down. A level-3 put cannot be quicker than its own hoist.
    hoist = ctx.hoist_ms(level)
    place = max(ctx.putaway_ms(f"putaway-place:{key}") // 2, 2 * hoist + config.active().policy.times.rack_handling_ms)
    haul, arrive_at_bay, _, _ = yield from ctx.approach(
        destination, place, lambda t: ctx.move(from_loc, destination, worker.speed, at=t, who=worker)
    )
    move_at = haul.start
    confirm = arrive_at_bay + place

    move_event = ctx.log.emit(
        ts=move_at,
        type="PUTAWAY_MOVE",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "lpn": pallet, "asnId": asn_id},
        from_loc=from_loc,
        to_loc=destination,
        dur_ms=haul.dur_ms,
        payload={
            **haul.motion,
            "qty": qty,
            "equipment": worker.equipment,
            "level": level,
            "hoistMs": hoist,
            # When the mast starts coming down: the place window ends with the descent.
            "downAt": confirm - hoist,
        },
    )

    ctx.take(from_loc, sku, qty, move_at)
    ctx.put(destination, sku, qty, confirm)
    # Booked into it now, so the pallet's own stock keeps the place from here (`_free_place`).
    _claimed(ctx).discard(destination)

    confirm_event = ctx.log.emit(
        ts=confirm,
        type="PUTAWAY_CONFIRM",
        actor_id=worker.id,
        refs={"taskId": task_id, "sku": sku, "lpn": pallet, "asnId": asn_id},
        from_loc=from_loc,
        to_loc=destination,
        payload={
            "qty": qty,
            "travelMs": to_pallet.dur_ms + haul.dur_ms,
            "handleMs": pick_up + place,
            "equipment": worker.equipment,
            "level": level,
        },
    )

    ctx.log.ledger(
        id=task_id,
        type="PUTAWAY",
        status="DONE",
        operator_id=worker.id,
        equipment_id=worker.equipment,
        sku=sku,
        qty=qty,
        lpn=pallet,
        from_loc=from_loc,
        to_loc=destination,
        zone=ctx.zone_of(destination),
        assigned_ts=at,
        start_ts=start,
        end_ts=confirm,
        travel_ms=to_pallet.dur_ms + haul.dur_ms,
        handle_ms=pick_up + place,
        event_ids=[assign_event["id"], move_event["id"], confirm_event["id"]],
    )

    worker.at = destination
    worker.free_at = confirm
    if config.active().world.demand.cycle_stock and getattr(ctx, "asrs", None) is not None:
        # In the shuttle building a pallet in reserve is decant's to call: once it is there.
        from flows import asrs as asrs_flow

        if confirm > ctx.now:
            yield ctx.env.timeout(confirm - ctx.now)
        asrs_flow.after_putaway(ctx)
