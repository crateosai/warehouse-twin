"""Scheduled trucks on a day with store routes (the shuttle study's new day).

Stores sit on routes, and each route's trucks leave on a schedule (`demand.assign_trucks`).
Three things change in the building when they do, and only on such a day:

1. **Pallets build by truck.** A sort lane is its route's, and its end builds one truck's
   freight to a pallet on the lane's two pallet spots, in departure order. A pallet takes
   cartons until the next does not fit by cube or by weight (`pallet.py`), and stays open for
   its truck's freight until then: no timer closes a pallet that still has room while its
   truck's cartons are coming. A truck's carton that finds both spots building other trucks'
   pallets waits on the lane, and the pallet that has been building longest is closed so a
   spot comes free; a truck's last pallet is closed as its last carton lands, or at the
   truck's cut if freight is still to come then (`LanePallets`).
2. **Trailers keep the schedule.** Each truck's trailer comes to the gate, is called to its
   route's door an hour before departure and loads its pallets as they are staged. Complete,
   it leaves at its departure. Missing freight, it waits up to a quarter of an hour and leaves;
   what is not aboard has missed its truck and goes on the route's next one, or, after the
   route's last, on a sweep trailer at the end of the day (`ScheduledDispatcher`).
3. **The building keeps count of each truck** (`Trucks`): the cartons made for its stores, its
   orders released, and its cartons aboard its own trailer, which is what "complete" means.

The yard, doors, staging lanes and loading are the twin's own (`flows/yard.py`,
`flows/outbound.py`); this module decides when and for whom they work.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass, field

import simpy

import config
import demand as demand_mod
import pallet as pallet_mod
import standards as standards_mod
from flows import yard as yard_flow
from sim import SimContext, check_can_close


class Trucks:
    """What the building knows of each scheduled truck as the day goes."""

    def __init__(self, master) -> None:
        self.master = master
        self.of_order = {oid: o.truck_id for oid, o in master.orders.items()}
        #: Cartons made for the truck's orders, as each order is released and cartonized.
        self.expected: dict[str, int] = defaultdict(int)
        #: The truck's orders released so far.
        self.released: dict[str, int] = defaultdict(int)
        #: The truck's own cartons aboard its own trailer.
        self.aboard: dict[str, int] = defaultdict(int)
        #: Trucks whose trailer has closed its doors.
        self.gone: set[str] = set()
        #: Called with the truck when one of its cartons is set aside (`LanePallets`).
        self.on_set_aside: list = []

    def released_order(self, order_id: str, cartons: int) -> None:
        truck = self.of_order[order_id]
        self.released[truck] += 1
        self.expected[truck] += cartons

    def set_aside(self, order_id: str) -> None:
        """A carton made for the order came up empty and is set aside: its truck expects one fewer."""
        truck = self.of_order[order_id]
        self.expected[truck] -= 1
        for told in self.on_set_aside:
            told(truck)

    def all_released(self, truck: str) -> bool:
        return self.released[truck] >= len(self.master.trucks[truck].order_ids)

    def complete(self, truck: str) -> bool:
        """Every order of the truck released, and every carton made for it aboard it."""
        return self.all_released(truck) and self.aboard[truck] >= self.expected[truck]

    def departs(self, truck: str) -> int:
        return self.master.trucks[truck].departs


# -- pallets by truck at a sort lane's end ------------------------------------------------------


@dataclass
class _Pallet:
    """One truck's pallet building on one of a lane's spots."""

    key: str
    truck: str
    spot: int
    claimed: int = 0
    landed: int = 0
    first_at: int | None = None
    #: The cube and weight of the cartons placed on it.
    load: pallet_mod.Load = field(default_factory=pallet_mod.Load)
    #: Takes no more cartons: full, its truck's last carton on it, cut, or closed to free its spot.
    closed: bool = False
    wrapped: bool = False
    cartons: list = field(default_factory=list)


class LanePallets:
    """A sort lane's end on a day of scheduled trucks: one truck's freight to a pallet, on the
    lane's pallet spots, built in departure order.

    A spot is held from a pallet's first carton until the shipper's jack moves off with it, so
    two pallets never stand on one spot. A carton for a truck with no pallet building claims a
    free spot; with none free it waits on the lane, the earliest truck's carton first, and the
    pallet that has been building longest is closed so its spot frees. A pallet closes when it
    is full by cube, when its truck's next carton does not fit it by cube or by weight, or when
    its truck's last carton is on it, and is wrapped once every carton claimed for it has
    landed.

    A pallet with room left is not closed on a timer while its truck's freight is coming: the
    plan counts a truck's pallets by cube and weight (`pallet.count`), and a pallet cut short
    is one more than it planned to wrap, stage and load. What closes a pallet that is still
    open is its truck's cut (`_cut`), the last moment it can be wrapped, staged and loaded by
    the departure. A pallet started after the cut closes when the build timeout has run from
    its first carton.
    """

    def __init__(self, ctx: SimContext, end) -> None:
        self.ctx = ctx
        self.end = end
        self.holder: list[_Pallet | None] = [None] * len(end.spots)
        self.open: dict[str, _Pallet] = {}
        self.pallets: dict[str, _Pallet] = {}
        self.claimed: dict[str, int] = defaultdict(int)
        self.count: dict[str, int] = defaultdict(int)
        self.waiting: list[tuple[int, int, simpy.Event]] = []
        self.seq = 0
        #: Times a carton waited on the lane for a spot, and pallets closed to free one.
        self.waits = 0
        self.forced = 0
        #: By truck: cartons landed on its pallets, spots its pallets hold, and its pallets
        #: handed to a shipper to wrap and stage. The release plan reads them (`flows/release.py`).
        self.landed_by: dict[str, int] = defaultdict(int)
        self.held_by: dict[str, int] = defaultdict(int)
        self.wrapped_by: dict[str, int] = defaultdict(int)
        ctx.trucks.on_set_aside.append(self._set_aside)

    def _done(self, truck: str) -> bool:
        """Every carton the truck will have is claimed on this lane."""
        trucks = self.ctx.trucks
        return trucks.all_released(truck) and self.claimed[truck] >= trucks.expected[truck]

    def claim(self, order, litres: float, kg: float):
        """A process step: the pallet and place for this order's carton, which takes this cube
        and weighs this much, waiting for a spot."""
        truck = order.truck_id
        departs = self.ctx.trucks.departs(truck)
        while True:
            pallet = self.open.get(truck)
            if pallet is not None and not pallet.closed and not pallet.load.takes(litres, kg):
                # It does not fit: the pallet closes, and the carton starts the truck's next.
                self._close(pallet)
                pallet = None
            if pallet is not None and not pallet.closed:
                slot = pallet.claimed
                pallet.claimed += 1
                pallet.load.add(litres, kg)
                self.claimed[truck] += 1
                if pallet.load.full():
                    pallet.closed = True
                    self.open.pop(truck, None)
                return (pallet.key, slot, self.end.spots[pallet.spot]), pallet
            free = [i for i, held in enumerate(self.holder) if held is None]
            if free:
                spot = free[0]
                pallet = _Pallet(key=f"{self.end.spots[spot]}#{truck}#{self.count[truck]}", truck=truck, spot=spot)
                self.count[truck] += 1
                self.holder[spot] = pallet
                self.held_by[truck] += 1
                self.open[truck] = pallet
                self.pallets[pallet.key] = pallet
                continue
            # Both spots are building other trucks' pallets: wait on the lane, and close the one
            # that has been building longest so its spot comes free.
            self.waits += 1
            building = [p for p in self.holder if p is not None and not p.closed and p.landed > 0]
            freeing = any(p is not None and p.closed for p in self.holder)
            if building and not freeing:
                oldest = min(building, key=lambda p: (p.first_at, p.key))
                self._close(oldest)
                self.forced += 1
            self.seq += 1
            event = self.ctx.env.event()
            heapq.heappush(self.waiting, (departs, self.seq, event))
            yield event

    def _close(self, pallet: _Pallet) -> None:
        pallet.closed = True
        if self.open.get(pallet.truck) is pallet:
            self.open.pop(pallet.truck)
        self._wrap_if_ready(pallet)

    def land(self, built, palletize) -> None:
        """A carton is on its pallet now."""
        pallet = self.pallets[built.group]
        pallet.cartons.append(built)
        pallet.landed += 1
        self.landed_by[pallet.truck] += 1
        self._palletize = palletize
        if pallet.first_at is None:
            pallet.first_at = self.ctx.now
            self.ctx.tasks.append(self.ctx.env.process(self._timeout(pallet)))
        if self._done(pallet.truck):
            pallet.closed = True
            if self.open.get(pallet.truck) is pallet:
                self.open.pop(pallet.truck)
        self._wrap_if_ready(pallet)

    def _set_aside(self, truck: str) -> None:
        """A carton of the truck was set aside empty. If the truck's open pallet now has its
        last carton claimed, it closes: no later landing would close it, and it would stand on
        its spot until the truck's cut."""
        pallet = self.open.get(truck)
        if pallet is not None and self._done(truck):
            self._close(pallet)

    def _cut(self, truck: str) -> int:
        """When the truck's pallets are closed whatever is on them: its staged-by time
        (`ScheduledDispatcher`) less one pallet labelled, wrapped and staged at the standard."""
        std = standards_mod.of(self.ctx)
        return self.ctx.master.trucks[truck].staged_by - (std.ms("close_and_stage") if std is not None else 0)

    def _timeout(self, pallet: _Pallet):
        """Close the pallet at its truck's cut, or one started after the cut when the build
        timeout has run from its first carton."""
        from flows.outbound import BUILD_TIMEOUT_MS

        cut = self._cut(pallet.truck)
        yield self.ctx.env.timeout(cut - self.ctx.now if cut > self.ctx.now else BUILD_TIMEOUT_MS())
        if not pallet.wrapped:
            self._close(pallet)

    def _wrap_if_ready(self, pallet: _Pallet) -> None:
        if pallet.wrapped or not pallet.closed or pallet.landed < pallet.claimed or not pallet.cartons:
            return
        pallet.wrapped = True
        self.wrapped_by[pallet.truck] += 1
        self._palletize._wrap(pallet.cartons, self.ctx.now, on_lifted=lambda: self._free(pallet))

    def _free(self, pallet: _Pallet) -> None:
        """The pallet has left its spot: the earliest truck waiting takes it."""
        if self.holder[pallet.spot] is pallet:
            self.holder[pallet.spot] = None
            self.held_by[pallet.truck] -= 1
        waiting, self.waiting = sorted(self.waiting), []
        for _, _, event in waiting:
            event.succeed()


# -- trailers on the schedule -------------------------------------------------------------------


class ScheduledDispatcher:
    """Outbound by the schedule: each truck's trailer at its route's door an hour before it
    leaves, loaded as its pallets are staged, leaving on time when complete.

    A loader comes to a trailer when it has freight staged for it and goes on to other doors
    when it has none: a door crew works the doors of its routes, not one trailer for an hour.
    A trailer loads its own truck's freight first, then any of its route's freight that missed
    an earlier truck. Freight that misses the route's last truck leaves on a sweep trailer once
    the day's work is done. The interface is the live dispatcher's (`generate.OutboundDispatcher`),
    so the day's drain runs either.
    """

    def __init__(self, ctx: SimContext, yard, site: yard_flow.Site) -> None:
        self.ctx = ctx
        self.yard = yard
        self.site = site
        self.doors = sorted(loc.id for loc in ctx.fac.locations.values() if loc.type == "DOCK_OUT")
        policy = config.active().policy.dispatch
        self.spot_ms = int(policy.spot_before_minutes * 60_000)
        self.lead_ms = int(policy.yard_lead_minutes * 60_000)
        self.hold_ms = int(policy.hold_for_freight_minutes * 60_000)
        self.staged_ms = int(policy.staged_by_minutes * 60_000)
        self.settle_ms = int(policy.door_close_seconds * 1000)
        self.cycle_ms = int(policy.carried_cutoff_seconds * 1000)
        #: Staged freight not yet aboard, by route carrier.
        self.pending: dict[str, list] = {}
        #: Trailers on a door now, by route carrier: truck id -> the event that wakes it.
        self._docked: dict[str, dict[str, simpy.Event | None]] = defaultdict(dict)
        self._sweeping: set[str] = set()
        self.index = 0
        self.closing = False
        self.closed = False
        self.trailers: list[simpy.Process] = []
        trucks = ctx.trucks
        self._of_route: dict[str, list[str]] = defaultdict(list)
        #: With engineered standards (``policy.standards``) a truck's staged-by time is its own:
        #: its pallets loaded at the standard and the door shut before it leaves.
        std = standards_mod.of(ctx)
        for truck in ctx.master.trucks.values():
            truck.spot_at = truck.departs - self.spot_ms
            truck.staged_by = truck.departs - (std.truck_staged_by_ms(truck) if std is not None else self.staged_ms)
            self._of_route[truck.carrier].append(truck.id)
            self.trailers.append(ctx.env.process(self._truck(truck)))
        self.trucks = trucks

    # -- freight -----------------------------------------------------------------------

    def _truck_of(self, unit) -> str:
        return self.trucks.of_order[unit.order_id]

    def offer(self, staged: list) -> None:
        """Absorb newly staged units; wake the trailers of their routes, or sweep at the end."""
        for unit in staged:
            carrier = self.ctx.master.carrier_of_order[unit.order_id]
            self.pending.setdefault(carrier, []).append(unit)
        staged.clear()
        for carrier in sorted(self.pending):
            if not self.pending[carrier]:
                continue
            for truck in sorted(self._docked[carrier]):
                self._wake(carrier, truck)
            if self.closing and carrier not in self._sweeping and self._route_done(carrier):
                self._sweep(carrier)

    def run(self, staged: list):
        """Absorb freight staged anywhere, every minute, until the day is closed."""
        while not self.closed:
            self.offer(staged)
            check_can_close(self.ctx.env, self.ctx.tasks)
            yield self.ctx.env.timeout(60_000)

    def close(self) -> None:
        """No more freight will be staged: wake every trailer on a door, and sweep a route whose
        last truck has gone with its freight still staged."""
        self.closing = True
        for carrier in sorted(self._docked):
            for truck in sorted(self._docked[carrier]):
                self._wake(carrier, truck)
        self.offer([])

    def _route_done(self, carrier: str) -> bool:
        return all(t in self.trucks.gone for t in self._of_route.get(carrier, ()))

    def _wake(self, carrier: str, truck: str) -> None:
        event = self._docked[carrier].get(truck)
        if event is not None and not event.triggered:
            event.succeed()

    def _eligible(self, truck, *, carried: bool) -> list:
        """Staged freight this truck's trailer may take now: its own, then, when ``carried``, its
        route's freight that missed an earlier truck, oldest truck first."""
        units = self.pending.get(truck.carrier, [])
        own = [u for u in units if self._truck_of(u) == truck.id]
        own.sort(key=lambda u: (u.ready_at, u.actor_id))
        if not carried:
            return own
        missed = [u for u in units if self._truck_of(u) != truck.id and self._truck_of(u) in self.trucks.gone]
        missed.sort(key=lambda u: (self.trucks.departs(self._truck_of(u)), u.ready_at, u.actor_id))
        return own + missed

    # -- one truck's trailer -----------------------------------------------------------

    def _new_trailer(self, carrier: str, *, cutoff: int, appointment: int):
        ctx = self.ctx
        self.index += 1
        load_id = f"LOAD-{self.index:03d}"
        trailer_id = f"TRL-O-{self.index:03d}"
        door = self.yard.door_for(carrier, self.site.busy)
        load = demand_mod.Load(id=load_id, carrier=carrier, door_id=door, cutoff=cutoff, order_ids=[])
        trailer = demand_mod.Trailer(id=trailer_id, carrier=carrier, direction="OUT", appointment=appointment, load_id=load_id)
        ctx.master.loads[load_id] = load
        ctx.master.trailers[trailer_id] = trailer
        return load, trailer, door

    def _truck(self, truck):
        """A truck's trailer, as a process: at the gate before its spot, on its door an hour
        before departure, loaded, and off on the schedule."""
        ctx = self.ctx
        env = ctx.env
        gate_at = truck.spot_at - self.lead_ms
        if gate_at > env.now:
            yield env.timeout(gate_at - env.now)
        appointment = ctx.now + ctx.disruptions.trailer_delay_ms(truck.carrier, ctx.now)
        load, trailer, door = self._new_trailer(truck.carrier, cutoff=truck.departs, appointment=appointment)
        truck.trailer_id, truck.load_id = trailer.id, load.id
        state = {"complete": False}
        yield from yard_flow.visit(
            ctx, self.site, trailer=trailer, door_id=door, doors=self.doors,
            work=lambda docked_at: self._load(truck, load, trailer, door, state),
            settle_ms=self.settle_ms, called_at=truck.spot_at,
            on_depart=lambda: {"truckId": truck.id, "scheduledDepart": truck.departs, "complete": state["complete"]},
        )
        if self.closing:
            self.offer([])

    def _load(self, truck, load, trailer, door: str, state: dict):
        """Load the truck's freight as it is staged until it is complete and due, or until it
        has waited its hold for freight that has not come. Returns when its doors shut."""
        ctx = self.ctx
        env = ctx.env
        trucks = self.trucks
        close_at = truck.departs - self.settle_ms
        leave_by = close_at + self.hold_ms
        self._docked[truck.carrier][truck.id] = None
        done = ctx.now
        first = [True]
        while True:
            complete = trucks.complete(truck.id)
            now = ctx.now
            if (complete and now >= close_at) or now >= leave_by:
                break
            if self.closing and not complete and not self._eligible(truck, carried=False):
                # Nothing more will be staged: what is missing is not coming.
                if now >= close_at:
                    break
            # Freight that missed an earlier truck goes aboard while there is time to stow it
            # before the doors shut; the truck's own freight always does.
            carried = now + self.cycle_ms <= close_at
            if self._eligible(truck, carried=carried):
                done = yield from self._with_loader(truck, load, trailer, door, leave_by, close_at, first)
                continue
            target = close_at if (complete or self.closing) else leave_by
            if target <= now:
                target = leave_by
            wake = self._docked[truck.carrier][truck.id] = env.event()
            yield wake | env.timeout(max(0, target - now))
            self._docked[truck.carrier][truck.id] = None
        del self._docked[truck.carrier][truck.id]
        trucks.gone.add(truck.id)
        state["complete"] = trucks.complete(truck.id)
        return max(done, ctx.now)

    def _with_loader(self, truck, load, trailer, door: str, leave_by: int, close_at: int, first: list):
        """A loader to the door, to load what is staged for the trailer and go."""
        ctx = self.ctx
        env = ctx.env
        req = ctx.pool.request(env, "LOADER", door)
        if not req.bound.triggered:
            yield req.bound | env.timeout(max(0, leave_by - ctx.now))
            if not req.bound.triggered and ctx.pool.withdraw(req):
                return ctx.now
        loader = req.bound.value
        loader.free_at = max(loader.free_at, ctx.now)
        try:
            # Moved here from other work, or back to its own: the equipment it takes.
            yield from ctx.kit(loader, "LOADER")
            done = ctx.now
            while True:
                complete = self.trucks.complete(truck.id)
                carried = ctx.now + self.cycle_ms <= close_at
                units = self._eligible(truck, carried=carried)
                if not units or ctx.now >= leave_by or (complete and ctx.now >= close_at):
                    break
                unit = units[0]
                self.pending[truck.carrier].remove(unit)
                own = self._truck_of(unit) == truck.id
                done = yield from yard_flow.load_one(
                    ctx, loader=loader, load=load, trailer=trailer, door_id=door, unit=unit, yard=self.yard,
                    first=first[0], start_extra={"truckId": truck.id, "scheduledDepart": truck.departs},
                )
                first[0] = False
                if own:
                    self.trucks.aboard[truck.id] += max(1, len(unit.manifest))
        finally:
            req.done.succeed()
        return done

    # -- after the route's last truck -------------------------------------------------------

    def _sweep(self, carrier: str) -> None:
        """A trailer for a route's freight that missed its last truck, at the end of the day."""
        ctx = self.ctx
        self._sweeping.add(carrier)
        load, trailer, door = self._new_trailer(carrier, cutoff=ctx.now, appointment=ctx.now)
        self.trailers.append(ctx.env.process(yard_flow.visit(
            ctx, self.site, trailer=trailer, door_id=door, doors=self.doors,
            work=lambda docked_at: self._sweep_load(carrier, load, trailer, door),
            settle_ms=self.settle_ms,
        )))

    def _sweep_load(self, carrier: str, load, trailer, door: str):
        ctx = self.ctx
        done = ctx.now
        req = ctx.pool.request(ctx.env, "LOADER", door)
        loader = yield req.bound
        loader.free_at = max(loader.free_at, ctx.now)
        aboard = []
        try:
            yield from ctx.kit(loader, "LOADER")
            while self.pending.get(carrier):
                units = self.pending[carrier]
                units.sort(key=lambda u: (self.trucks.departs(self._truck_of(u)), u.ready_at, u.actor_id))
                unit = units.pop(0)
                aboard.append(unit)
                done = yield from yard_flow.load_one(
                    ctx, loader=loader, load=load, trailer=trailer, door_id=door, unit=unit, yard=self.yard,
                    first=len(aboard) == 1,
                )
        finally:
            req.done.succeed()
        load.cutoff = max((u.ready_at for u in aboard), default=load.cutoff)
        self._sweeping.discard(carrier)
        return done
