"""Restocking a building that runs every day (the shuttle study's new day).

Where stock follows a reorder cycle (``world.demand.cycle_stock``), what comes in is put where
it is picked from, and pick faces are kept stocked from reserve all day.

1. **Cases to their slots.** A slow mover arrives as cases, a lot of each SKU on a mixed pallet
   (`flows/inbound.py`). In a building of shelf slots a reach truck takes the mixed pallet from
   its receiving spot round the module in the pick loop's order and sets each lot down at its
   SKU's slot (`case_tour`): direct to the pick location, no reserve between. A lot the slot has
   no room for goes to reserve instead, as a pallet does. In a shuttle building the mixed pallet
   goes to decant instead (`flows/asrs.py::receive_lots`).
2. **Replenishment in layers** (``policy.restock.layered``, `Replenisher`). Each face's need is
   raised as a task, and the reach trucks take the most urgent first: *hot*, work already
   released at a face beyond what it holds; *demand*, a truck about to be released whose lines
   at a face are beyond what it holds; *min*, a face at or under its minimum with room for
   more; and *top-off*, a face under its maximum while a reach truck stands idle, fewest days
   of cover first. Each fills the face to its maximum from its reserve. A face's need waits
   until a truck is free, so a more urgent one raised meanwhile goes first.

A pick that finds its face short says why (`short_cause`): the building had none of the SKU
anywhere else, or it had some and it did not reach the face in time.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import config
import demand as demand_mod
from flows import amr as amr_flow
from flows import replen as replen_flow
from routing import Stop
from sim import SimContext, Worker

#: The order the layers are taken in, most urgent first.
RANK = {"hot": 0, "demand": 1, "min": 2, "topoff": 3}

#: Why a pick came up short (`short_cause`).
NO_STOCK = "no stock in the building"
NOT_REPLENISHED = "not replenished in time"
NOT_DECANTED = "not decanted in time"


def on() -> bool:
    """Whether stock follows a reorder cycle today."""
    return config.active().world.demand.cycle_stock


def short_cause(ctx: SimContext, sku: str, at: str, ts: int, *, shuttle: bool = False) -> str:
    """Why a pick of ``sku`` at ``at`` came up short at ``ts``: the building held none of it
    anywhere else then, or it did and it was not brought to the pick location in time."""
    for key, units in ctx.inv.items():
        loc, _, s = key.partition("|")
        if s == sku and loc != at and ctx.on_hand_at(loc, sku, ts) > 0:
            return NOT_DECANTED if shuttle else NOT_REPLENISHED
    for key in ctx.deltas:
        loc, _, s = key.partition("|")
        if s == sku and loc != at and key not in ctx.inv and ctx.on_hand_at(loc, sku, ts) > 0:
            return NOT_DECANTED if shuttle else NOT_REPLENISHED
    return NO_STOCK


# -- cases straight to their slots ----------------------------------------------------------


@dataclass
class Lot:
    """One SKU's cases off an inbound trailer: its units, the LPN it was scanned in as, and
    where it goes."""

    sku: str
    qty: int
    lpn: str
    asn_id: str
    dest: str = ""


def receive(ctx: SimContext, spot: str, lots: list[Lot], at: int) -> None:
    """A mixed pallet of cases lands on ``spot`` at ``at``: in a shuttle building it waits for
    decant (`flows/asrs.py::receive_lots`); in a building of slots it goes to them."""
    from flows import asrs as asrs_flow

    if asrs_flow.on():
        asrs_flow.receive_lots(ctx, spot, lots, at)
    else:
        receive_cases(ctx, spot, lots, at)


def receive_cases(ctx: SimContext, spot: str, lots: list[Lot], at: int) -> None:
    """A mixed pallet of cases has landed on its receiving spot: a reach truck takes it round
    the module to the lots' slots. A lot whose slot has no room for it is put away to reserve,
    as a pallet is (`flows/inbound.py::_free_place`); with no reserve place free it goes to its
    slot all the same."""
    from flows import inbound as inbound_flow

    to_slots: list[Lot] = []
    for lot in lots:
        slot = ctx.master.slot_of_sku[lot.sku]
        place = None
        if ctx.on_hand_final(slot.face_id, lot.sku) + lot.qty > slot.capacity:
            place, _ = inbound_flow._free_place(ctx, lot.sku)
        if place is None:
            lot.dest = slot.face_id
            to_slots.append(lot)
            continue
        inbound_flow._putaway(
            ctx, sku=lot.sku, qty=lot.qty, pallet=lot.lpn, from_loc=spot, at=at, asn_id=lot.asn_id,
            key=f"{lot.asn_id}:{lot.lpn}", destination=place,
        )
    if not to_slots:
        return
    ordered = tour_order(ctx, to_slots)
    ctx.task(
        "PUTAWAY", at, spot,
        lambda worker: case_tour(ctx, worker=worker, spot=spot, lots=ordered, key=f"{ordered[0].asn_id}:{ordered[0].lpn}"),
    )


def tour_order(ctx: SimContext, lots: list[Lot]) -> list[Lot]:
    """Lots in the order a truck sets them down: those in a robot or cart module in its pick
    loop's order (`flows/amr.py::pick_sequence`), so a truck only ever waits for a bay further
    along; then any others, by location."""
    module = [lot for lot in lots if ctx.is_robot_bay(lot.dest)]
    others = sorted((lot for lot in lots if not ctx.is_robot_bay(lot.dest)), key=lambda lot: (lot.dest, lot.sku))
    stops = amr_flow.pick_sequence(ctx, [Stop(loc_id=lot.dest, aisle=None, z=0.0, payload=lot) for lot in module]) if module else []
    return [stop.payload for stop in stops] + others


def _stand_key(ctx: SimContext, loc_id: str) -> tuple:
    """Lots set down from one place: a robot bay's truck bays, else the location itself."""
    if ctx.is_robot_bay(loc_id):
        return tuple(amr_flow.truck_bays(loc_id))
    return (loc_id,)


def _place_ms(ctx: SimContext, key: str, lot: Lot) -> int:
    """A lot's time at its destination on a putaway tour: at a pick slot the stop and each
    case; anywhere else, or with no slot stop set (``policy.times.slot_stop_ms`` 0), half the
    putaway draw whatever its cases."""
    times = config.active().policy.times
    if times.slot_stop_ms > 0 and ctx.fac.locations[lot.dest].type in replen_flow.SLOT_FACES:
        return times.slot_stop_ms + -(-lot.qty // ctx.master.skus[lot.sku].units_per_case) * times.slot_case_ms
    return ctx.putaway_ms(f"putaway-place:{key}:{lot.lpn}") // 2


def case_tour(ctx: SimContext, *, worker: Worker, spot: str, lots: list[Lot], key: str):
    """One reach truck's trip with a pallet of lots: lift it at ``spot``, then set each lot down
    at its destination, in the order given, from one stand a bay. A process step.

    The truck lifts the pallet and every lot on it rides the truck from then (a ``PUTAWAY_MOVE``
    that goes nowhere for each, so the replay carries them). Each stand is driven to as a
    replenishment's face is, its bays in a robot or cart module claimed first, in the pick
    loop's order, so a truck only ever waits for a bay further along the loop. Each lot is a
    ``PUTAWAY_CONFIRM`` from the receiving spot to its destination, and a row of the ledger:
    the first carries the drive to the pallet and its lift, each stand's first carries the drive
    to it. Returns when the last lot is down."""
    env = ctx.env
    task_id = f"PUT-{ctx.next_id('PUT'):06d}"
    pick_up = ctx.putaway_ms(f"putaway-lift:{key}") // 2
    here = worker.at
    to_pallet, at_pallet, _, _ = yield from ctx.approach(
        spot, pick_up, lambda t: ctx.move(here, spot, worker.speed, at=t, who=worker)
    )
    start = to_pallet.start
    refs = {"taskId": task_id, "asnId": lots[0].asn_id}
    assign = ctx.log.emit(
        ts=start, type="PUTAWAY_ASSIGN", actor_id=worker.id,
        refs={**refs, "sku": lots[0].sku, "lpn": lots[0].lpn},
        from_loc=worker.at, to_loc=spot, dur_ms=to_pallet.dur_ms,
        payload={**to_pallet.motion, "qty": sum(l.qty for l in lots), "equipment": worker.equipment, "lots": len(lots)},
    )
    worker.at = spot
    lifted = at_pallet + pick_up
    worker.free_at = lifted
    yield env.timeout(lifted - ctx.now)
    point = to_pallet.path[-1]
    aboard = {}
    for lot in lots:
        ctx.take(spot, lot.sku, lot.qty, lifted)
        aboard[lot.lpn] = ctx.log.emit(
            ts=lifted, type="PUTAWAY_MOVE", actor_id=worker.id, refs={**refs, "sku": lot.sku, "lpn": lot.lpn},
            from_loc=spot, to_loc=spot, dur_ms=0,
            payload={"path": [point], "qty": lot.qty, "equipment": worker.equipment, "level": 0, "hoistMs": 0, "downAt": lifted},
        )
    groups: list[list[Lot]] = []
    for lot in lots:
        if groups and _stand_key(ctx, groups[-1][0].dest) == _stand_key(ctx, lot.dest):
            groups[-1].append(lot)
        else:
            groups.append([lot])
    at_loc = spot
    first_row = True
    robot = False
    #: When the row before ended: each row's window runs from there to its own confirm.
    ended = lifted
    for group in groups:
        stand = group[0].dest
        robot = ctx.is_robot_bay(stand)
        claims = (yield from replen_flow._claim_bays(ctx, stand)) if robot else []
        places = [_place_ms(ctx, key, lot) for lot in group]
        src = at_loc
        leg, arrive, _, _ = yield from ctx.approach(
            stand, sum(places), lambda t, src=src, stand=stand: ctx.move(src, stand, worker.speed, at=t, who=worker)
        )
        if robot:
            amr_flow.hold_bays(ctx, worker.id, claims)
        move = ctx.log.emit(
            ts=leg.start, type="PUTAWAY_MOVE", actor_id=worker.id, refs={**refs, "sku": group[0].sku, "lpn": group[0].lpn},
            from_loc=src, to_loc=stand, dur_ms=leg.dur_ms,
            payload={**leg.motion, "qty": group[0].qty, "equipment": worker.equipment, "level": 0, "hoistMs": 0, "downAt": arrive + places[0]},
        )
        t = arrive
        for i, (lot, place) in enumerate(zip(group, places)):
            confirm = t + place
            ctx.put(lot.dest, lot.sku, lot.qty, confirm)
            travel = leg.dur_ms if i == 0 else 0
            handle = place + (pick_up if first_row else 0)
            confirm_event = ctx.log.emit(
                ts=confirm, type="PUTAWAY_CONFIRM", actor_id=worker.id, refs={**refs, "sku": lot.sku, "lpn": lot.lpn},
                from_loc=spot, to_loc=lot.dest,
                payload={"qty": lot.qty, "travelMs": travel + (to_pallet.dur_ms if first_row else 0), "handleMs": handle, "equipment": worker.equipment, "level": 0},
            )
            # Each row's events lie in its own window: the lift and every lot's boarding with the
            # first, a stand's drive with its first lot.
            ids = (
                ([assign["id"]] + [e["id"] for e in aboard.values()] if first_row else [])
                + ([move["id"]] if i == 0 else []) + [confirm_event["id"]]
            )
            ctx.log.ledger(
                id=f"{task_id}.{lot.lpn}", type="PUTAWAY", status="DONE", operator_id=worker.id, equipment_id=worker.equipment,
                sku=lot.sku, qty=lot.qty, lpn=lot.lpn, from_loc=spot, to_loc=lot.dest, zone=ctx.zone_of(lot.dest),
                assigned_ts=start if first_row else ended, start_ts=start if first_row else ended, end_ts=confirm,
                travel_ms=travel + (to_pallet.dur_ms if first_row else 0), handle_ms=handle, event_ids=ids,
            )
            first_row = False
            t = ended = confirm
        worker.at = stand
        worker.free_at = t
        if t > ctx.now:
            yield env.timeout(t - ctx.now)
        at_loc = stand
    if robot:
        yield from replen_flow._clear_robot_bay(ctx, worker, at_loc, ctx.now)
    return ctx.now


# -- replenishment in layers ----------------------------------------------------------------


@dataclass
class Need:
    face: str
    sku: str
    trigger: str
    raised: int
    wave_id: str | None = None


def most_urgent(needs, cover) -> Need:
    """The need a free reach truck takes: by layer (`RANK`), then the face with the fewest days
    of cover (``cover(need)``), then by face so the choice never depends on dict order."""
    return min(needs, key=lambda n: (RANK[n.trigger], cover(n), n.face))


class Replenisher:
    """The warehouse system's replenishment, in layers, for a building of pick faces.

    Needs wait here, one a face, and are given to the reach trucks one at a time as they free,
    the most urgent first: by layer, then fewest days of cover. A face with a task under way
    takes no second one; when the task lands the face is looked at again.
    """

    def __init__(self, ctx: SimContext) -> None:
        self.ctx = ctx
        self.cfg = config.active().policy.restock
        self.needs: dict[str, Need] = {}
        self.busy: set[str] = set()
        self.unbound = 0
        #: Tasks given to a truck, by layer, and how many moved nothing (the source was empty
        #: by the time a truck took it).
        self.raised = Counter()
        self.trucks = ctx.pool.of_role("REPLEN")
        if not self.trucks:
            raise config.ConfigError("replenishment in layers needs reach trucks on the roster: set policy.roster.replen_trucks")
        self.faces = [slot for slot in ctx.master.slots.values() if slot.face_type != "ASRS"]

    # -- what a face needs ------------------------------------------------------------------

    def _cover(self, face: str, sku: str) -> float:
        f = self.ctx.master.forecast.get(sku, 0.0)
        return self.ctx.on_hand_final(face, sku) / f if f > 0 else float("inf")

    def raise_need(self, face: str, sku: str, trigger: str, wave_id: str | None = None) -> None:
        """A face needs stock for a reason (a layer). With a need already waiting, the more
        urgent reason stands, except that a demand need is not made hot by its truck's release:
        it was raised ahead of the work, which is what demand replenishment is."""
        ctx = self.ctx
        if face in self.busy or not replen_flow.sources_for(ctx, sku, face, ctx.now):
            return
        need = self.needs.get(face)
        if need is None:
            self.needs[face] = Need(face, sku, trigger, ctx.now, wave_id)
        elif RANK[trigger] < RANK[need.trigger] and need.trigger != "demand":
            need.trigger, need.wave_id = trigger, wave_id
        self.dispatch()

    def check(self, face: str, sku: str) -> None:
        """A face's stock has changed hands: released work on it, or a task landed. Under what
        released work will take it is hot; at or under its minimum, with room for more, it needs
        its min. A full face needs nothing: a slot whose minimum is its capacity is at its
        minimum when full, and a need raised then would move nothing, take no time and be raised
        again as it ended, so the day would never end."""
        slot = self.ctx.master.slots.get(face)
        if slot is None:
            return
        available = self.ctx.on_hand_final(face, sku)
        if available < 0:
            self.raise_need(face, sku, "hot")
        elif available <= slot.replen_min and available < slot.capacity:
            self.raise_need(face, sku, "min")

    def plan(self, *, wave_id: str, orders: list, hot: bool) -> dict:
        """A truck's lines against the faces they will be picked from: each face they need more
        of than it holds is a demand need, or a hot one when the truck is already released."""
        ctx = self.ctx
        demand: dict[tuple[str, str], int] = {}
        for order in orders:
            for line in order.lines:
                slot = ctx.master.slot_of_sku.get(line.sku)
                if slot is None or slot.face_type == "ASRS" or line.pick_type == "PALLET":
                    continue
                demand[(slot.face_id, line.sku)] = demand.get((slot.face_id, line.sku), 0) + line.qty
        for (face, sku), needed in sorted(demand.items()):
            if ctx.on_hand_final(face, sku) < needed:
                self.raise_need(face, sku, "hot" if hot else "demand", wave_id)
        return {}

    # -- giving needs to trucks -------------------------------------------------------------

    def over(self) -> bool:
        """Picking is over for the day, or the day's window has closed: no more top-offs."""
        ctx = self.ctx
        if ctx.now >= demand_mod.WINDOW_END:
            return True
        release = getattr(ctx, "release", None)
        if release is not None and release.unreleased():
            return False
        board = getattr(ctx, "_cart_board", None) or getattr(ctx, "_amr_board", None)
        return not board and getattr(ctx, "_cart_queued", 0) == 0 and getattr(ctx, "_amr_queued", 0) == 0

    def _topoff(self) -> Need | None:
        """The face with the fewest days of cover that is under its maximum by at least the
        top-off's cases and has stock in reserve, or None."""
        ctx = self.ctx
        best: tuple | None = None
        for slot in self.faces:
            if slot.face_id in self.busy or slot.face_id in self.needs or not slot.reserve_ids:
                continue
            case = ctx.master.skus[slot.sku].units_per_case
            available = ctx.on_hand_final(slot.face_id, slot.sku)
            if slot.capacity - available < self.cfg.topoff_min_cases * case:
                continue
            f = ctx.master.forecast.get(slot.sku, 0.0)
            cover = available / f if f > 0 else float("inf")
            if best is not None and (cover, slot.face_id) >= best[0]:
                continue
            if not replen_flow.sources_for(ctx, slot.sku, slot.face_id, ctx.now):
                continue
            best = ((cover, slot.face_id), slot)
        if best is None:
            return None
        slot = best[1]
        return Need(slot.face_id, slot.sku, "topoff", ctx.now)

    def dispatch(self) -> None:
        """Give the most urgent needs to the reach trucks standing idle, one each; with no need
        waiting, an idle truck tops a face off."""
        ctx = self.ctx
        idle = sum(
            1 for w in self.trucks
            if ctx.pool.is_idle(w) and ctx.disruptions.worker_available(w.id, w.role, w.equipment, ctx.now)
        )
        while self.unbound < idle:
            if self.needs:
                need = most_urgent(self.needs.values(), lambda n: self._cover(n.face, n.sku))
                del self.needs[need.face]
            elif not self.over():
                need = self._topoff()
                if need is None:
                    return
            else:
                return
            self._submit(need)

    def _submit(self, need: Need) -> None:
        ctx = self.ctx
        sources = replen_flow.sources_for(ctx, need.sku, need.face, ctx.now)
        if not sources:
            return
        self.busy.add(need.face)
        self.unbound += 1
        self.raised[need.trigger] += 1

        def run():
            req = ctx.pool.request(ctx.env, "REPLEN", sources[0])
            worker = yield req.bound
            self.unbound -= 1
            worker.free_at = max(worker.free_at, ctx.now)
            yield from ctx.kit(worker, "REPLEN")
            slot = ctx.master.slots[need.face]
            want = slot.capacity - ctx.on_hand_final(need.face, need.sku)
            source = next(iter(replen_flow.sources_for(ctx, need.sku, need.face, ctx.now)), None)
            if want > 0 and source is not None:
                yield from replen_flow._run(
                    ctx, worker=worker, source=source, face_id=need.face, sku=need.sku, want=want,
                    wave_id=need.wave_id, booked=lambda at, qty: None, trigger=need.trigger,
                )
            req.done.succeed()
            self.busy.discard(need.face)
            self.check(need.face, need.sku)
            self.dispatch()

        ctx.tasks.append(ctx.env.process(run()))

    def idle(self, worker: Worker) -> None:
        """A unit has freed with nothing queued for it (`flows/equipment.py::unit`)."""
        if worker.role == "REPLEN":
            self.dispatch()

    def poll(self):
        """Idle trucks look for a face to top off every so often, until picking is over: faces
        fall under their maximum as they are picked without anyone being told."""
        env = self.ctx.env
        step = int(self.cfg.topoff_poll_seconds * 1000)
        while not self.over():
            self.dispatch()
            yield env.timeout(step)


# -- the stock check ------------------------------------------------------------------------


def stock_check(ctx: SimContext) -> dict:
    """Stock as the day ends against the day's start, by velocity class, in units: what the
    building opened with, received and picked, what it closed with, and where it stands at the
    close by kind of location. Open plus received less picked is the close, or the day lost
    or made stock."""
    skus, locations = ctx.master.skus, ctx.fac.locations
    out: dict[str, dict] = {}

    def row(sku: str) -> dict:
        return out.setdefault(skus[sku].velocity, {"open": 0, "received": 0, "picked": 0, "close": 0, "at": {}})

    keys = set(ctx.inv) | set(ctx.deltas)
    for key in sorted(keys):
        loc, _, sku = key.partition("|")
        if sku not in skus:
            continue
        r = row(sku)
        opened = ctx.inv.get(key, 0)
        closed = opened + sum(delta for _, delta in ctx.deltas.get(key, ()))
        r["open"] += opened
        r["close"] += closed
        if closed:
            kind = locations[loc].type if loc in locations else loc
            r["at"][kind] = r["at"].get(kind, 0) + closed
    for e in ctx.log.events:
        p = e.get("payload") or {}
        if e["type"] == "RECEIPT_SCAN":
            row(e["refs"]["sku"])["received"] += int(p.get("qty") or 0)
        elif e["type"] == "PICK_CONFIRM" and e.get("refs", {}).get("sku") in skus:
            row(e["refs"]["sku"])["picked"] += int(p.get("qty") or 0)
    for r in out.values():
        r["at"] = dict(sorted(r["at"].items()))
    return dict(sorted(out.items()))


def summary(ctx: SimContext) -> str:
    """The day's restocking in a line, for the run's output: receipts, putaways, replenishment
    by layer, and decant's waits for an empty tote."""
    events = ctx.log.events
    scans = [e for e in events if e["type"] == "RECEIPT_SCAN"]
    cases = sum(1 for e in scans if (e.get("payload") or {}).get("kind") == "CASE")
    replen = Counter((e.get("payload") or {}).get("trigger", "-") for e in events if e["type"] == "REPLEN_CONFIRM")
    waits = [int((e.get("payload") or {}).get("waitMs") or 0) for e in events if e["type"] == "ASRS_DECANT"]
    line = (
        f"  restock · {len(scans) - cases} pallets and {cases} case lots received · "
        f"{sum(1 for e in events if e['type'] == 'PUTAWAY_CONFIRM')} put away · replenishments {dict(sorted(replen.items()))}"
    )
    module = getattr(ctx, "asrs", None)
    if module is not None:
        line += f" · decant waited {sum(waits) / 60_000:.0f} min for empty totes"
        if module.left_at_receiving:
            units = sum(lot.qty for lot in module.left_at_receiving)
            line += f"\n  WARNING: {len(module.left_at_receiving)} case lots ({units} units) still at receiving: no empty tote could come to decant them"
    return line
