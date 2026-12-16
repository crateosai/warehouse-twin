"""Release by truck (the shuttle study's new day).

On a day of scheduled trucks (`flows/trucks.py`) work is released by truck, not by the clock,
the way a store-replenishment DC releases it. Each truck is its own wave.

1. **A latest release for every truck**, worked backwards from its departure: the time to
   sort, palletize, stage and load (``policy.waves.downstream_minutes``), a buffer
   (``buffer_minutes``), and the truck's picking time at the building's standard rate, its
   lines over ``standard_lines_per_hour`` a picker or a station times the pickers or stations
   on the roster, or in a robot building a zone associate times the roster's zone associates
   (`crew`). The pass runs from the last departure back, and a truck must be picked
   before the truck behind it starts, so where departures bunch the earlier trucks start
   earlier and the crew is never asked for more than it has (`latest_releases`).
2. **Wave runs.** Trucks whose departures fall within ``run_minutes`` of the first, one a
   route, release together at the earliest latest release among them (`runs`).
3. **Pull forward.** When the pickers or stations run out of released work, the next truck in
   departure order whose route's sort lane has a pallet spot for it and whose route's staging
   lanes have room for its pallets releases early. Its pallets wait in staging for its
   trailer, which keeps its schedule. Lanes and staging are the only limit, and the trailer's
   door call bounds how soon freight can leave. With ``release_when_stocked`` a truck is also
   pulled forward only once its lines can be allocated where they are picked, as far as the
   day's stock can cover them (`_short_of_stock`).

Replenishment leads the picking as it led the clock's waves: a truck's replenishment is
planned once the trucks ahead of it in the release order amount to less than the
replenishment lead (``replen_lead_minutes`` plus the reach truck's own) of the crew's standard
work, and at the latest that lead before its run's release.

With engineered labour standards (``policy.standards.on``, `standards.py`) each truck's
downstream time is its own, its pallets palletized, staged and loaded at the standard; its
replenishment lead is the standard time of the replenishment its lines are planned to need over
the crew that does it; a receipt serves a truck only once its dock-to-stock time after its
appointment has passed; and in a cart building a truck's own latest release leaves its longest
cart at one picker's standard rate (`TruckRelease._cart_floor`).

The picking flows say when their released work has run out (`cartpick.py`, `asrs.py`, and
`amr.py`, where it is a robot standing idle with no mission queued), and a minute's poll
catches the rest: a truck held back for its lane or staging goes as soon as there is room and
someone is idle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import config
import demand as demand_mod
import pallet as pallet_mod
import shifts as shifts_mod
import standards as standards_mod
from flows import asrs as asrs_flow
from flows import replen as replen_flow
from flows.outbound import REPLEN_LEAD_MS
from sim import SimContext

HOUR_MS = 3_600_000
MINUTE_MS = 60_000
#: How often idle pickers or stations look again for a truck held back for room.
POLL_MS = 60_000


@dataclass
class Planned:
    """One truck in the release plan."""

    truck: object
    index: int
    wave_id: str
    lines: int
    cartons: int
    #: What the truck's cartons weigh together, and the pallets they make, as planned.
    kg: float = 0.0
    pallets: int = 0
    latest: int = 0
    run: int = 0
    released: int | None = None
    pulled: bool = False
    replen: dict | None = None
    #: With ``release_when_stocked``: units of each SKU the truck waits to find where it is
    #: picked before it is pulled forward, and the SKU it was last found short of.
    waits: dict | None = None
    short: str | None = None


def latest_releases(
    departs: list[int], lines: list[int], *, lines_per_hour: float, before_ms: int | list[int],
    rate_at: Callable[[int], float] | None = None, opens: int | None = None,
) -> list[int]:
    """Each truck's latest release, trucks in departure order: picked ``before_ms`` ahead of its
    departure (one time for every truck, or each truck's own) at ``lines_per_hour`` for the whole
    crew, and before the truck behind it starts.
    A finite-capacity backward pass: the crew works one truck at a time, last truck first.

    On a day of shifts, ``rate_at(t)`` is the crew's planned rate in lines an hour at ``t``, by
    the people on shift and out of their breaks, and the pass runs back a minute at a time to
    ``opens``; work left before then is at ``lines_per_hour``, the whole crew's."""
    out = [0] * len(departs)
    behind: int | None = None
    rates: dict[int, float] = {}
    for i in reversed(range(len(departs))):
        finish = departs[i] - (before_ms[i] if isinstance(before_ms, list) else before_ms)
        if behind is not None:
            finish = min(finish, behind)
        if rate_at is None:
            out[i] = finish - round(lines[i] / lines_per_hour * HOUR_MS)
        else:
            t, left = finish, float(lines[i])
            floor = opens if opens is not None else finish
            while left > 0 and t > floor:
                t0 = t - MINUTE_MS
                if t0 not in rates:
                    rates[t0] = rate_at(t0)
                step = rates[t0] * MINUTE_MS / HOUR_MS
                if 0 < left <= step:
                    # The last part of a minute.
                    t -= round(left / rates[t0] * HOUR_MS)
                    left = 0.0
                    break
                left -= step
                t = t0
            out[i] = t - round(max(0.0, left) / lines_per_hour * HOUR_MS)
        behind = out[i]
    return out


def runs(routes: list[str], departs: list[int], run_ms: int) -> list[list[int]]:
    """Trucks, in departure order, as wave runs: a run takes the trucks leaving within
    ``run_ms`` of its first, one a route. Indices into the lists."""
    out: list[list[int]] = []
    for i, (route, at) in enumerate(zip(routes, departs)):
        run = out[-1] if out else None
        if run is None or at - departs[run[0]] >= run_ms or route in {routes[j] for j in run}:
            out.append([i])
        else:
            run.append(i)
    return out


def crew() -> tuple[str, int]:
    """The picking crew the standard rate is per head of: cart pickers, or staffed stations,
    or the zone associates of a robot module, who do its picking."""
    roster = config.active().policy.roster
    if roster.cart_pickers > 0:
        return "CART_PICKER", roster.cart_pickers
    if roster.gtp_pickers > 0:
        return "GTP_PICKER", roster.gtp_pickers
    if roster.robots > 0 and roster.zone_pickers > 0:
        return "ZONE_PICKER", roster.zone_pickers
    raise config.ConfigError(
        "release by truck needs cart pickers, a shuttle module's stations, or a robot module's zone associates on the roster"
    )


class TruckRelease:
    """The day's release by truck, as the WMS runs it: a plan made as the day opens, a run at a
    time on its schedule, and a truck pulled forward whenever the crew runs out of work."""

    def __init__(self, ctx: SimContext, *, yard, release, plan_replen, idle) -> None:
        """``release(orders, wave_id, at, face_ready, extra)`` releases a wave now;
        ``plan_replen(orders, wave_id, hot)`` plans its replenishment and returns its
        face_ready, ``hot`` when the truck is being released as it is planned;
        ``idle()`` says whether a picker or station stands with no released work."""
        if ctx.trucks is None or not ctx.master.trucks:
            raise config.ConfigError("release by truck needs a day of store routes: set world.demand.routes")
        policy = config.active().policy
        waves = policy.waves
        self.ctx, self.yard = ctx, yard
        self._release, self._plan_replen, self.idle = release, plan_replen, idle
        self.pull = waves.pull_forward
        _, heads = crew()
        #: The crew's standard rate, lines an hour.
        self.rate = waves.standard_lines_per_hour * heads
        self.replen_lead = REPLEN_LEAD_MS() + replen_flow.REPLEN_LEAD_MS
        master = ctx.master
        trucks = sorted(master.trucks.values(), key=lambda t: (t.departs, t.id))
        self.plan: list[Planned] = []
        for i, truck in enumerate(trucks):
            orders = [master.orders[oid] for oid in truck.order_ids]
            freight = standards_mod.truck_freight(ctx, truck)
            self.plan.append(Planned(
                truck=truck, index=i, wave_id=f"WAVE-{i + 1:02d}",
                lines=sum(len(o.lines) for o in orders), cartons=len(freight),
                kg=sum(kg for _, kg in freight), pallets=pallet_mod.count(freight),
            ))
        before = int((waves.downstream_minutes + waves.buffer_minutes) * 60_000)
        #: Engineered standards (``policy.standards``): each truck's downstream time by its
        #: pallets in place of the assumed one, the buffer as it is.
        self.standards = standards_mod.of(ctx)
        if self.standards is not None:
            buffer = int(waves.buffer_minutes * 60_000)
            before = []
            for p in self.plan:
                pallets = p.pallets
                down = self.standards.downstream_ms(pallets)
                before.append(down + buffer)
                self.standards.trucks.setdefault(p.truck.id, {}).update({"pallets": pallets, "downstreamMs": down})
        rate_at = None
        if ctx.shifts is not None:
            # A day of shifts: the crew at work by the shift plan, never more than the roster.
            role, heads = crew()
            per_head = waves.standard_lines_per_hour
            rate_at = lambda t: per_head * shifts_mod.coverage(ctx.shifts, role, heads, t, cap=heads)  # noqa: E731
        latest = latest_releases(
            [p.truck.departs for p in self.plan], [p.lines for p in self.plan], lines_per_hour=self.rate, before_ms=before,
            rate_at=rate_at, opens=demand_mod.WINDOW_START,
        )
        if self.standards is not None and crew()[0] == "CART_PICKER":
            latest = self._cart_floor(latest, before, waves.standard_lines_per_hour)
        for p, at in zip(self.plan, latest):
            p.latest = at
        #: Each truck's replenishment lead: the assumed one for every truck, or its own standard.
        self.leads = [self.replen_lead] * len(self.plan)
        if self.standards is not None:
            self.leads = self.standards.replen_leads(self.plan, heads_at=self.standards.crew_at)
        self.runs = runs([p.truck.route for p in self.plan], [p.truck.departs for p in self.plan], int(waves.run_minutes * 60_000))
        for r, members in enumerate(self.runs):
            for i in members:
                self.plan[i].run = r + 1
        self.of_truck = {p.truck.id: p for p in self.plan}
        self._busy = False
        #: Times the next truck in departure order was held back, by what: room on its lane, in
        #: staging, or its stock where it is picked.
        self.held = {"lane": 0, "staging": 0, "stock": 0}
        self.when_stocked = waves.release_when_stocked
        if self.when_stocked:
            self._plan_stock()

    def _cart_floor(self, latest: list[int], before: list[int], per_head: float) -> list[int]:
        """With standards, in a cart building: a truck's own latest release leaves time for its
        longest cart. A cart carries ``cart.positions`` cartons and one picker walks it, so a
        truck of a few carts takes a cart's picking however many pickers stand idle. Its
        longest cart is a full cart of the truck's mean carton, at one picker's standard rate,
        its cartons counted as the plan counts them, cubed in pick-path order as a cart cubes
        them (`standards.truck_freight`).
        The backward pass still counts the crew's hours, one truck at a time; the floor is the
        truck's own critical path and does not hold back the trucks ahead of it, since a cart
        takes one picker and the rest go on."""
        positions = config.active().policy.cart.positions
        out = list(latest)
        for i, p in enumerate(self.plan):
            cart_lines = p.lines * min(1.0, positions / p.cartons) if p.cartons else p.lines
            cart_ms = round(cart_lines / per_head * HOUR_MS)
            self.standards.trucks.setdefault(p.truck.id, {}).update({"cartons": p.cartons, "cartPickMs": cart_ms})
            out[i] = min(out[i], p.truck.departs - before[i] - cart_ms)
        return out

    # -- what is left ------------------------------------------------------------------

    def unreleased(self) -> list[Planned]:
        return [p for p in self.plan if p.released is None]

    def run_release(self, members: list[int]) -> int:
        """When a run releases on its schedule: its earliest latest release, never before the
        window opens."""
        return max(demand_mod.WINDOW_START, min(self.plan[i].latest for i in members))

    # -- stock for a truck pulled forward ------------------------------------------------

    def _plan_stock(self) -> None:
        """What each truck waits to find where it is picked: of each SKU it takes, as much as the
        day's stock covers. The day's stock is the building's at the open and what the inbound
        appointments bring by the truck's latest release, met truck by truck in departure order;
        a truck is released at its latest release whatever, so a receipt due later cannot serve
        it. A face holds no more than its capacity, so a truck never waits for more than that."""
        master = self.ctx.master
        supply: dict[str, int] = {}
        for key, units in master.inventory.items():
            sku = key.split("|", 1)[1]
            supply[sku] = supply.get(sku, 0) + units
        receipts: dict[str, list[tuple[int, int]]] = {}
        for asn in master.asns.values():
            # With standards, a receipt counts from its appointment plus its dock-to-stock time.
            ready = asn.appointment + (self.standards.receipt(asn)["dockToStockMs"] if self.standards is not None else 0)
            for line in asn.lines:
                receipts.setdefault(line.sku, []).append((ready, line.pallets * line.units_per_pallet))
        used: dict[str, int] = {}
        for p in self.plan:
            need: dict[str, int] = {}
            for oid in p.truck.order_ids:
                for line in master.orders[oid].lines:
                    if line.pick_type == "EACH":
                        need[line.sku] = need.get(line.sku, 0) + line.qty
            waits = {}
            for sku, qty in need.items():
                due = sum(units for at, units in receipts.get(sku, ()) if at <= p.latest)
                cover = max(0, min(qty, supply.get(sku, 0) + due - used.get(sku, 0)))
                used[sku] = used.get(sku, 0) + cover
                slot = master.slot_of_sku.get(sku)
                if slot is not None and slot.face_type != "ASRS":
                    cover = min(cover, slot.capacity)
                if cover > 0:
                    waits[sku] = cover
            p.waits = waits

    def _stocked(self, sku: str) -> int:
        """Units of a SKU the release can allocate now where it is picked: the shuttle module, or
        the SKU's face, less what released work has allocated there. In a shuttle building every
        each line is picked from the module, a SKU with a reserve slot or not."""
        if asrs_flow.on():
            return self.ctx.on_hand_final(asrs_flow.STORAGE, sku)
        slot = self.ctx.master.slot_of_sku.get(sku)
        if slot is None:
            return 1 << 62
        return self.ctx.on_hand_final(slot.face_id, sku)

    def _short_of_stock(self, p: Planned) -> bool:
        """Whether a truck still waits for any of its stock where it is picked. The SKU last
        found short is looked at first."""
        if not p.waits:
            return False
        if p.short is not None and self._stocked(p.short) < p.waits[p.short]:
            return True
        for sku, qty in p.waits.items():
            if self._stocked(sku) < qty:
                p.short = sku
                return True
        p.short = None
        return False

    # -- room for a truck pulled forward ------------------------------------------------

    def _lane(self, carrier: str):
        lanes = getattr(self.ctx, "_amr_lanes", None)
        if lanes is None or carrier not in lanes["of"]:
            return None
        return lanes["of"][carrier][2].by_truck

    def _on_lane(self, p: Planned) -> bool:
        """Whether a released truck still has freight to come to its sort lane, or a pallet on
        one of the lane's spots."""
        lane = self._lane(p.truck.carrier)
        trucks = self.ctx.trucks
        tid = p.truck.id
        if not trucks.all_released(tid):
            return True
        if lane is None:
            return trucks.expected[tid] > 0
        return lane.landed_by[tid] < trucks.expected[tid] or lane.held_by[tid] > 0

    def _pallets(self, p: Planned) -> int:
        """Pallets the truck's freight makes: its plan's count, or once it is released with
        another number of cartons than planned, that number at the planned cartons' weight."""
        trucks = self.ctx.trucks
        cartons = trucks.expected[p.truck.id] if trucks.all_released(p.truck.id) else p.cartons
        if cartons == p.cartons:
            return p.pallets
        return pallet_mod.needed(cartons, p.kg * cartons / max(1, p.cartons))

    def room(self, p: Planned) -> bool:
        return self._room(p) is None

    def _room(self, p: Planned) -> str | None:
        """Whether the truck's route has a sort lane spot and staging room for it: fewer of the
        route's released trucks on its lane than the lane has pallet spots, and free staging
        lanes in the route's band for this truck's pallets and those still to come of the
        route's trucks already released."""
        carrier = p.truck.carrier
        on_lane = [q for q in self.plan if q.released is not None and q.truck.carrier == carrier and self._on_lane(q)]
        lane = self._lane(carrier)
        spots = len(lane.holder) if lane is not None else 2
        if len(on_lane) >= spots:
            return "lane"
        now = self.ctx.now
        free = sum(1 for spot in self.yard._by_carrier[carrier] if self.yard._lane_free.get(spot, 0) <= now)
        coming = 0
        for q in on_lane:
            wrapped = lane.wrapped_by[q.truck.id] if lane is not None else 0
            coming += max(0, self._pallets(q) - wrapped)
        return None if free >= coming + self._pallets(p) else "staging"

    def _next(self) -> Planned | None:
        """The next truck in departure order with room to go. The first unreleased truck held
        back is counted, by what held it. A truck waiting for its stock holds back its route's
        later trucks, which share its lane, and any later truck that needs the SKU it waits for,
        which would take that stock."""
        first = True
        routes: set[str] = set()
        skus: set[str] = set()
        for p in self.plan:
            if p.released is not None:
                continue
            why = None
            if self.when_stocked:
                if p.truck.route in routes or (p.waits and not skus.isdisjoint(p.waits)):
                    why = "stock"
                elif self._short_of_stock(p):
                    why = "stock"
                    skus.add(p.short)
                if why is not None:
                    routes.add(p.truck.route)
            if why is None:
                why = self._room(p)
            if why is None:
                return p
            if first:
                self.held[why] += 1
                first = False
        return None

    # -- releasing ---------------------------------------------------------------------

    def _plan_ahead(self) -> None:
        """Plan replenishment for the trucks next in line, until the trucks planned and not yet
        released amount to the replenishment lead of the crew's standard work. With standards,
        each truck's own lead: a truck is planned once the crew's standard picking ahead of it
        is less than its lead."""
        if self.standards is not None:
            longest = max(self.leads, default=0)
            ahead_ms = 0.0
            for p in self.plan:
                if p.released is not None:
                    continue
                if ahead_ms >= longest:
                    return
                if p.replen is None and ahead_ms < self.leads[p.index]:
                    self._replen(p)
                ahead_ms += p.lines / self.rate * HOUR_MS
            return
        budget = self.rate * self.replen_lead / HOUR_MS
        ahead = 0.0
        for p in self.plan:
            if p.released is not None:
                continue
            if ahead >= budget:
                return
            if p.replen is None:
                self._replen(p)
            ahead += p.lines

    def _replen(self, p: Planned, *, hot: bool = False) -> None:
        orders = [self.ctx.master.orders[oid] for oid in p.truck.order_ids]
        p.replen = self._plan_replen(orders, p.wave_id, hot)

    def _go(self, p: Planned, *, pulled: bool) -> None:
        ctx = self.ctx
        if p.replen is None:
            # Not planned ahead: its replenishment is raised as the truck is released.
            self._replen(p, hot=True)
        p.released, p.pulled = ctx.now, pulled
        orders = [ctx.master.orders[oid] for oid in p.truck.order_ids]
        self._release(orders, p.wave_id, ctx.now, p.replen, {
            "truckId": p.truck.id,
            "scheduledDepart": p.truck.departs,
            "latestRelease": p.latest,
            "pulledForward": pulled,
        })

    def starved(self) -> None:
        """A picker or station has run out of released work: the next truck with room goes now,
        and the next after it while anyone still stands idle."""
        if not self.pull or self._busy or all(p.released is not None for p in self.plan):
            return
        self._busy = True
        try:
            p = self._next()
            while p is not None:
                self._go(p, pulled=True)
                self._plan_ahead()
                if not self.idle():
                    break
                p = self._next()
        finally:
            self._busy = False

    # -- processes ---------------------------------------------------------------------

    def scheduled(self):
        """The runs on their schedule, as a process: each run's replenishment its lead ahead,
        then whatever of the run is not yet released, at the run's release."""
        env = self.ctx.env
        for members in self.runs:
            at = self.run_release(members)
            plan_at = max(demand_mod.WINDOW_START, at - max(self.leads[i] for i in members))
            if plan_at > env.now:
                yield env.timeout(plan_at - env.now)
            for i in members:
                if self.plan[i].released is None and self.plan[i].replen is None:
                    self._replen(self.plan[i])
            if at > env.now:
                yield env.timeout(at - env.now)
            for i in members:
                p = self.plan[i]
                if p.released is None:
                    if self.when_stocked and p.latest > env.now and self._short_of_stock(p):
                        # Its stock is not yet where it is picked: it goes when it is, and at
                        # its own latest release whatever.
                        self.ctx.tasks.append(env.process(self._when_stocked(p)))
                    else:
                        self._go(p, pulled=False)
            self._plan_ahead()

    def _when_stocked(self, p: Planned):
        """A truck of a run that waits for its stock, as a process: released on schedule once
        its stock is where it is picked, or at its own latest release."""
        env = self.ctx.env
        while p.released is None and env.now < p.latest and self._short_of_stock(p):
            yield env.timeout(min(POLL_MS, p.latest - env.now))
        if p.released is None:
            self._go(p, pulled=False)

    def poll(self):
        """Idle pickers or stations look again for a truck every minute, while any is left."""
        env = self.ctx.env
        while self.unreleased():
            if self.idle():
                self.starved()
            yield env.timeout(POLL_MS)
