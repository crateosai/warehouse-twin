"""Shuttle flow: a tote shuttle module, its goods-to-person stations and decant.

The module is a system with a controller of its own, and the flow keeps to that line. The
warehouse system releases a wave: it allocates each line against what the module holds,
cartonizes each order, and hands the cartons over. From there the controller runs the
work, and what it records is what a site's would:

1. A station takes the most urgent carton into a free position; its operator scans an
   erected carton in (``GTP_OPEN``).
2. The controller calls a source tote for each of the carton's lines: a tote already on its
   way to the station if one holds the SKU, else the stored tote the slotting rules pick. A
   shuttle brings it to the front of its aisle, a lift takes it down, and the loop carries
   it to the station's in-feed (one ``ASRS_MOVE``, the tote the actor, the shuttle's and the
   lift's part in it named).
3. At the port the operator picks every line the tote serves into its carton and confirms
   (``PICK_CONFIRM``). The tote goes on to another station that wants it, to decant if it is
   empty, or back into storage where the slotting rule in force puts it.
4. A carton with every line in it is closed and set on the takeaway belt (``CARTONIZE``),
   and from there it is the building's: the same belt, sorter and palletizers a robot
   module's cartons take.

Stock comes in at decant. A SKU whose stock in the module, less what released work will
take, falls below its trigger is replenished with a whole pallet from reserve: a reach
truck brings it to a decant station (a ``REPLEN`` task), and the operator fills empty
totes from it, each booked into the module as it is filled (``ASRS_DECANT``).

Every machine is a resource on the one clock: a shuttle a level, a lift pair an aisle, and a
buffer place each side of every level. The loop and decant's trunk are belts that never
stop: a tote joins one where a gap is coming and keeps its place on it, so totes ride a
pitch apart and none passes through another. Wherever a tote can stand (a station's in-feed
and its out leg, a lift's spurs, a decant siding) is a line that lets in only as many totes
as it has places. A tote that finds a line full waits where it is, or, on the loop, rides
round again, as a real one does.
"""

from __future__ import annotations

import bisect
import heapq
import math
from dataclasses import dataclass, field

import simpy

import asrs_plan as ap
import config
import facility as fac_mod
from asrs_system import AsrsSystem, Tote
import demand as demand_mod
from demand import tote_units, unit_litres
import pallet as pallet_mod
from pallet import CARTON_DIMS
import shifts as shifts_mod
import standards as standards_mod
from flows import amr as amr_flow
from flows import replen as replen_flow
from sim import SimContext, Worker

STORAGE = fac_mod.ASRS_STORAGE_ID
#: How many of the most urgent cartons a station looks through for one that shares SKUs
#: with the totes already on their way to it.
AFFINITY_WINDOW = 8


def on() -> bool:
    return fac_mod.ASRS_MODULE is not None


# -- a tote's trip as a path with times -------------------------------------------------------


class Trip:
    """Where a tote is from the start of a trip to its end: points, and when it is at each."""

    def __init__(self, point: tuple[float, float, float], at: int) -> None:
        self.points = [tuple(round(v, 3) for v in point)]
        self.times = [int(at)]

    @property
    def start(self) -> int:
        return self.times[0]

    @property
    def end(self) -> int:
        return self.times[-1]

    def hold(self, until: int) -> None:
        """Stand at the last point until ``until``."""
        if until > self.times[-1]:
            if len(self.points) > 1 and self.points[-2] == self.points[-1]:
                self.times[-1] = int(until)
            else:
                self.points.append(self.points[-1])
                self.times.append(int(until))

    def to(self, point: tuple[float, float, float], at: int) -> None:
        point = tuple(round(v, 3) for v in point)
        at = max(int(at), self.times[-1])
        if point == self.points[-1]:
            self.hold(at)
            return
        self.points.append(point)
        self.times.append(at)

    def ride(self, floor: list[tuple[float, float]], at: int, speed: float) -> int:
        """Along conveyor from the last point through ``floor``, starting at ``at``."""
        self.hold(at)
        t = float(max(at, self.times[-1]))
        x, _, z = self.points[-1]
        for nx, nz in floor:
            t += (abs(nx - x) + abs(nz - z)) / speed * 1000.0
            self.to((nx, ap.CONV_Y, nz), int(round(t)))
            x, z = nx, nz
        return self.times[-1]

    def motion(self) -> dict:
        return {
            "path": [[p[0], p[1], p[2]] for p in self.points],
            "timeline": [t - self.times[0] for t in self.times],
        }


class Lane:
    """An accumulating line. Totes stand in its places, the head first, and each moves up as
    the one ahead of it moves off. It lets in only as many totes as it has places, so a tote
    on it always has somewhere to stand: one that may not come in waits where it is, or, on
    the loop, rides round again."""

    def __init__(self, env: simpy.Environment, places: list[tuple[float, float]], *,
                 approach: list[tuple[float, float]] | None = None,
                 via: tuple[float, float] | None = None, head_ms: int | None = None) -> None:
        self.env = env
        self.places = list(places)
        self.slots = [simpy.Resource(env, 1) for _ in places]
        self.tickets = simpy.Resource(env, len(places))
        #: Corners between where a tote comes in and the last place.
        self.approach = list(approach or [])
        #: A corner between the second place and the head, and what the last move takes if it
        #: is the system indexing a tote in and not just a tote rolling up.
        self.via = via
        self.head_ms = head_ms

    def open(self) -> bool:
        """Whether a tote may come in now."""
        return self.tickets.count < self.tickets.capacity and not self.tickets.queue

    def ticket(self):
        """The right to come in: granted at once when the line is open, else when a tote leaves."""
        return self.tickets.request()

    def enter(self, trip: Trip, speed: float):
        """Take a tote holding a ticket from the line's entry up to its head, as a process.
        Returns its hold on the head place. A place frees as its tote starts to move off, so
        totes close up and move as a train, never through one another."""
        env = self.env
        i = len(self.places) - 1
        held = self.slots[i].request()
        arrive = trip.ride([*self.approach, self.places[i]], env.now, speed)
        if arrive > env.now:
            yield env.timeout(arrive - env.now)
        # By its ticket the last place is free by now: a tote that came in ahead has moved on.
        yield held
        while i > 0:
            ahead = self.slots[i - 1].request()
            yield ahead
            self.slots[i].release(held)
            floor = [self.places[i - 1]] if i > 1 or self.via is None else [self.via, self.places[0]]
            arrive = trip.ride(floor, env.now, speed)
            if i == 1 and self.head_ms is not None:
                arrive = max(arrive, env.now + self.head_ms)
                trip.times[-1] = arrive
            yield env.timeout(arrive - env.now)
            held, i = ahead, i - 1
        return held

    def leave(self, held, ticket) -> None:
        """The tote at the head starts to move off: its place and its ticket are free."""
        self.slots[0].release(held)
        self.tickets.release(ticket)


class Belt:
    """A conveyor that runs at one speed and on which a tote never stands: the loop, and
    decant's trunk.

    A tote on it is a phase: how far along it is, less how far the belt has run. That never
    changes while the tote rides, so two totes keep their distance exactly when their phases
    differ by a pitch, wherever on the belt each joined. Asking whether a tote may join is
    asking about phases, and a gap found is a gap kept."""

    def __init__(self, env: simpy.Environment, speed: float, pitch: float, length: float | None = None) -> None:
        self.env = env
        self.v = speed / 1000.0
        self.pitch = pitch
        #: A loop's length; ``None`` for a run with two ends.
        self.length = length
        self.phases: list[float] = []
        self._changed: simpy.Event | None = None

    def _phase(self, at: float, when: float) -> float:
        p = at - self.v * when
        return p % self.length if self.length else p

    def _behind(self, p: float) -> float | None:
        """How much later a tote wanting phase ``p`` must come to be a pitch behind the tote
        in its way, as distance; ``None`` if nothing is."""
        n = len(self.phases)
        if not n:
            return None
        i = bisect.bisect_left(self.phases, p)
        lower, upper = self.phases[i - 1], self.phases[i % n]
        if self.length:
            below, above = (p - lower) % self.length, (upper - p) % self.length
        else:
            below = p - lower if i > 0 else math.inf
            above = upper - p if i < n else math.inf
        clear = self.pitch - 1e-6
        if below < clear:
            return below + self.pitch
        if above < clear:
            return self.pitch - above
        return None

    def slot(self, at: float, earliest: int) -> int | None:
        """The first time from ``earliest`` a tote can be ``at`` this far along the belt clear
        of every tote on it; ``None`` if the belt has no gap for one."""
        when = int(earliest)
        for _ in range(len(self.phases) + 2):
            back = self._behind(self._phase(at, when))
            if back is None:
                return when
            when += int(math.ceil(back / self.v))
        return None

    def join(self, at: float, when: int) -> float:
        """Take the place found for ``when``; from now no other tote is given it."""
        p = self._phase(at, when)
        bisect.insort(self.phases, p)
        return p

    def leave(self, phase: float) -> None:
        i = bisect.bisect_left(self.phases, phase)
        if i >= len(self.phases) or self.phases[i] != phase:
            raise RuntimeError("a tote left a belt it was not on")
        del self.phases[i]
        if self._changed is not None and not self._changed.triggered:
            self._changed.succeed()

    def wait(self) -> simpy.Event:
        """Fires when a tote next leaves the belt."""
        if self._changed is None or self._changed.triggered:
            self._changed = self.env.event()
        return self._changed


def _after(env: simpy.Environment, delay: int, then) -> object:
    yield env.timeout(max(0, delay))
    then()


# -- work -------------------------------------------------------------------------------------


@dataclass
class Pick:
    """An order line's units in one carton."""

    job: "CartonJob"
    line: object
    qty: int
    planned: int = 0
    picked: int = 0

    @property
    def unplanned(self) -> int:
        return self.qty - self.planned


@dataclass
class Draw:
    """Units of a pick a presented tote gives."""

    pick: Pick
    comp: int
    qty: int
    planned_at: int


@dataclass
class CartonJob:
    lpn: str
    order: object
    wave_id: str
    picks: list[Pick]
    released: int
    due: int
    done: simpy.Event
    station: "Station | None" = None
    position: int = -1
    units: int = 0
    #: When the carton was scanned into its position, and its place in that order.
    opened: int = 0
    opened_seq: int = 0

    def complete(self) -> bool:
        return all(p.picked == p.qty for p in self.picks)


@dataclass
class Presentation:
    """A tote called to a station, and what it is there to give."""

    tote: Tote
    called: int
    draws: list[Draw] = field(default_factory=list)
    head: object = None
    place: object = None
    arrived: int | None = None


@dataclass(eq=False)
class Station:
    index: int
    id: str
    #: Who works it now. On a day of shifts, whoever is on duty and posted here (`_man`), and
    #: None while no one is.
    operator: Worker | None
    points: dict
    #: The in-feed line, whose head is the port, and the out leg back to the loop.
    lane: Lane
    out_lane: Lane
    #: Where the in-feed leaves the loop, and where the out leg joins it.
    entry: str
    merge: str
    positions: list
    #: How many source totes it may have called at once.
    queue: int = 1
    incoming: dict = field(default_factory=dict)
    at_port: Presentation | None = None
    wake: simpy.Event | None = None
    #: Since when the operator has stood ready for a tote with work called for.
    ready: int | None = None
    #: Waiting already stood before other work interrupted it, not yet booked on a pick.
    waited: int = 0
    #: Fired when someone is posted here, while the station waits for a person (`_man`).
    staff: simpy.Event | None = None
    #: A walk to the post not yet booked on a task there.
    walk_ms: int = 0
    present: bool = False

    def poke(self) -> None:
        if self.wake is not None and not self.wake.triggered:
            self.wake.succeed()

    def arrive(self, ctx: SimContext, tote: Tote, pres: Presentation, head, place) -> None:
        pres.head, pres.place, pres.arrived = head, place, ctx.now
        self.at_port = pres
        self.poke()


@dataclass(eq=False)
class Decant:
    index: int
    id: str
    pallet_loc: str
    #: Who works it now; None while no one is, on a day of shifts (`_man`).
    operator: Worker | None
    points: dict
    #: The siding empty totes wait on, whose head is the work position, and the one place
    #: past it a filled tote waits at for a gap on the trunk.
    lane: Lane
    foot: Lane
    #: Where the siding leaves the trunk, and where its foot joins it again.
    entry: str
    merge: str
    #: Empty totes still to call for the pallet in work, and totes called and not yet filled.
    need: int = 0
    pipeline: int = 0
    at_work: list = field(default_factory=list)
    wake: simpy.Event | None = None
    staff: simpy.Event | None = None
    walk_ms: int = 0
    #: At work on a pallet or a received lot.
    busy: bool = False
    #: When whoever works it now was posted here (a day of shifts).
    since: int = 0
    present: bool = False

    def poke(self) -> None:
        if self.wake is not None and not self.wake.triggered:
            self.wake.succeed()

    def arrive(self, ctx: SimContext, tote: Tote, pres, head, place) -> None:
        self.at_work.append((tote, head, place))
        self.poke()


class Asrs:
    """The module at work: its machines as resources, its stations, and its queues of work."""

    def __init__(self, ctx: SimContext, pack_line) -> None:
        env = ctx.env
        policy = config.active().policy
        self.ctx, self.pack_line = ctx, pack_line
        self.system: AsrsSystem = ctx.master.asrs_system
        self.g = g = fac_mod.ASRS_MODULE["plan"]
        self.cfg, self.times = policy.asrs, policy.times
        aisles, levels = g["aisles"], g["levels"]
        one = lambda: simpy.Resource(env, 1)  # noqa: E731
        self.shuttle = [[one() for _ in range(levels)] for _ in range(aisles)]
        self.out_buf = [[one() for _ in range(levels)] for _ in range(aisles)]
        self.in_buf = [[one() for _ in range(levels)] for _ in range(aisles)]
        self.out_lift = [one() for _ in range(aisles)]
        self.in_lift = [one() for _ in range(aisles)]
        # The conveyors: the loop and decant's trunk as belts that never stop, and a line a
        # tote can stand on wherever one joins or leaves them.
        speed = self.cfg.conveyor_speed
        self.nodes, _ = ap.network(g)
        loop = ap.ring(g)
        self.ring_at: dict[str, float] = loop["at"]
        self.ring = Belt(env, speed, ap.BELT_PITCH, loop["length"])
        #: The lifts stop feeding the loop past this many totes on it, so what is on it can
        #: always get off: the loop never fills.
        self.ring_limit = int(0.75 * loop["length"] / ap.BELT_PITCH)
        self.trunk = Belt(env, speed, ap.BELT_PITCH)
        self.trunk_at: dict[str, float] = ap.trunk(g)["at"] if g["decant_zs"] else {}
        self.out_spur = [Lane(env, ap.out_spur(g, k)) for k in range(aisles)]
        self.in_lane = [Lane(env, ap.in_spur(g, k)) for k in range(aisles)]
        self.back = Lane(env, ap.decant_return(g))
        #: Totes on their way out of, and in to, each aisle: what its lifts have to do.
        self.out_load = [0] * aisles
        self.in_load = [0] * aisles
        self.backlog: list[CartonJob] = []
        self.decant_jobs: list[tuple] = []
        #: Units of each SKU called from reserve and not yet decanted.
        self.inbound: dict[str, int] = {}
        #: Mixed pallets of cases received for decant, in the order they landed (a tiebreak in
        #: ``decant_jobs``), and lots no decant station reached because no empty tote could come
        #: (`receive_lots`).
        self.receipts = 0
        self.left_at_receiving: list = []
        #: Decant on demand (``demand_decant``): each SKU a truck next in line takes more of than
        #: the module holds, with its place in decant (ahead of any days of cover, the truck
        #: leaving first first) and the units that truck takes (`decant_for`).
        self.wanted: dict[str, tuple[float, int]] = {}
        #: Each line's units by SKU of the orders whose truck's replenishment is planned and that
        #: are not yet released, by order: they will take the module's stock before a truck
        #: planned after them (`decant_for`, `release`).
        self.planned: dict[str, dict[str, int]] = {}
        #: Units of each order line still to pick, and how many it was released short.
        self.line_left: dict[str, int] = {}
        self.line_short: dict[str, int] = {}
        #: On a day of cycle stock, why a line released short was short (`_short_cause`).
        self.line_cause: dict[str, str] = {}
        self.line_parts: dict[str, int] = {}
        #: Waves still to come, when the day says how many (``None``: not known, and picking
        #: is never over), and empty totes on their way back into storage from a station.
        #: Decant waits for an empty tote only while one can still come.
        self.waves_left: int | None = None
        self.returning = 0
        #: Totes at or on their way to a station with every unit they hold promised to lines
        #: there: they will leave it empty.
        self.doomed: set[int] = set()

        pickers = sorted(ctx.pool.of_role("GTP_PICKER"), key=lambda w: w.id)
        stations = len(g["station_xs"])
        #: A day of shifts staffs its stations and decant from whoever is on duty (`_man`): the
        #: people on the roster, and None at each post until someone is posted there.
        self.posted = ctx.shifts is not None
        if self.posted:
            self.people = pickers + sorted(ctx.pool.of_role("DECANTER"), key=lambda w: w.id)
            self.post_of: dict[str, object] = {}
            pickers_at = [None] * min(len(pickers), stations)
        elif len(pickers) > stations:
            raise fac_mod.LayoutError(f"{len(pickers)} station operators and {stations} stations: lower the roster's gtp_pickers")
        else:
            pickers_at = pickers
        self.stations: list[Station] = []
        for operator, j in zip(pickers_at, fac_mod.gtp_staffed(len(pickers_at))):
            p = ap.station_points(g, j)
            out = ap.station_out(g, j)
            self.stations.append(Station(
                index=j, id=fac_mod.gtp_station_id(j), operator=operator, points=p,
                lane=Lane(env, [p["port"], *p["queue"]], via=p["in"], head_ms=self.times.gtp_tote_ms),
                out_lane=Lane(env, out["places"], approach=out["approach"]),
                entry=f"DS{j}", merge=f"MS{j}",
                positions=[None] * self.cfg.carton_positions,
            ))
        # Each station's release window: the nearest station's, and a tote more for every so
        # much longer the ride from the lifts to it is.
        length = loop["length"]
        rides = {
            st.index: sum((self.ring_at[st.entry] - self.ring_at[f"MO{k}"]) % length for k in range(aisles)) / aisles
            for st in self.stations
        }
        for st in self.stations:
            longer = (rides[st.index] - min(rides.values())) / speed * 1000.0
            st.queue = self.cfg.station_queue + int(longer // self.cfg.station_ride_ms)
        decanters = sorted(ctx.pool.of_role("DECANTER"), key=lambda w: w.id)
        if self.posted:
            # Every decant station a decanter, or a station operator moved to decant, can work.
            movers = len(pickers) if ctx.shifts.moves else 0
            decanters = [None] * min(len(g["decant_zs"]), len(decanters) + movers)
        elif len(decanters) > len(g["decant_zs"]):
            raise fac_mod.LayoutError(f"{len(decanters)} decant operators and {len(g['decant_zs'])} decant stations: lower the roster's decanters")
        self.decants: list[Decant] = []
        for j, operator in enumerate(decanters):
            p = ap.decant_points(g, j)
            self.decants.append(Decant(
                index=j, id=fac_mod.decant_station_id(j), pallet_loc=fac_mod.decant_pallet_id(j),
                operator=operator, points=p,
                lane=Lane(env, [p["work"], *p["queue"]], approach=[self.nodes[f"E{j}"]]),
                foot=Lane(env, [self.nodes[f"F{j}"]]),
                entry=f"DD{j}", merge=f"MD{j}",
            ))

    # -- decant's empty totes ---------------------------------------------------------------

    def feed(self, dec: Decant) -> None:
        """Call stored empty totes for a decant station's pallet, as far as its siding has room.

        While a tote at a station has every unit it holds promised to lines there, and so will
        leave it empty, the siding's last place is kept for a tote picked empty: it goes to
        decant before a stored empty is fetched for that place (``_dismiss``). Filled from
        storage to the last place, a siding never had room for one, and every tote picked empty
        on eleven order books went back into storage to be fetched out again for decant."""
        room = len(dec.lane.places) - (1 if self.doomed else 0)
        if not _feeds(self.ctx, self, dec):
            return
        while dec.need > 0 and dec.pipeline < room:
            tote = self.system.empty_source(self.out_load)
            if tote is None:
                return
            tote.state = "claimed"
            dec.need -= 1
            dec.pipeline += 1
            self.ctx.env.process(_retrieve(self.ctx, self, tote, dec, None, "supply"))

    def wanting(self) -> Decant | None:
        """A decant station that wants an empty tote and has room on its siding for one."""
        best = [d for d in self.decants if d.need > 0 and d.pipeline < len(d.lane.places) and _feeds(self.ctx, self, d)]
        return min(best, key=lambda d: (d.pipeline, d.index)) if best else None

    def feed_all(self) -> None:
        """An empty tote has come into storage: decant stations short of one call it."""
        for dec in sorted(self.decants, key=lambda d: (d.pipeline, d.index)):
            self.feed(dec)

    def poke_decants(self) -> None:
        for dec in self.decants:
            dec.poke()

    def station_waits(self) -> bool:
        """A station with work for it waits for someone to work it (a day of shifts)."""
        return any(st.operator is None and st.staff is not None and not st.staff.triggered for st in self.stations)

    def picking_over(self) -> bool:
        """Every wave released and every carton closed: no station will empty a tote again."""
        return (
            self.waves_left is not None and self.waves_left <= 0 and not self.backlog
            and not any(st.incoming or any(st.positions) for st in self.stations)
        )

    def empty_can_come(self) -> bool:
        """Whether an empty tote can still come to decant: picking that can empty one, one in
        storage no decant station has called, or one on its way back into storage."""
        return (
            not self.picking_over() or self.returning > 0
            or any(self.system.totes[no].state == "stored" for no in self.system.empties)
        )

    def stock_back(self) -> None:
        """Stock has come back into storage or in at decant: stations with lines waiting on a
        tote look again."""
        for st in self.stations:
            st.poke()


def idle(ctx: SimContext) -> bool:
    """Whether the stations have run out of released work: a position free at a station and
    nothing on the backlog to open in it. On a day of shifts, at a station someone works, or
    with a station operator on duty and at no station."""
    module: Asrs = ctx.asrs
    if module.backlog:
        return False
    if not module.posted:
        return any(None in st.positions for st in module.stations)
    return any(None in st.positions and st.operator is not None and _may_open(ctx, module, st) for st in module.stations) or any(
        w.role == "GTP_PICKER" and not isinstance(module.post_of.get(w.id), Station) and _on(ctx, w) for w in module.people
    )


def start(ctx: SimContext, pack_line, waves: int | None = None) -> None:
    """Stand the module up on the clock: its stations and decant, each a process. ``waves``
    is how many waves the day releases, so the module knows when its picking is over."""
    ctx.asrs = module = Asrs(ctx, pack_line)
    module.waves_left = waves
    for st in module.stations:
        ctx.env.process(_operate(ctx, module, st))
    for dec in module.decants:
        ctx.env.process(_decant(ctx, module, dec))
    if module.posted:
        # A station's operator takes a break once its open cartons are done (`_may_open`).
        ctx.shifts.holds = lambda rid: isinstance(module.post_of.get(rid), Station) and _in_hand(module.post_of[rid])
        # Posts are staffed as each person's shift starts.
        for start_at in sorted({ctx.shifts.person(w.id).start for w in module.people if ctx.shifts.person(w.id)}):
            ctx.env.timeout(max(0, start_at - ctx.now)).callbacks.append(lambda _: _assign(ctx, module))


# -- posts: who works a station or a decant station, on a day of shifts -----------------------


def _on(ctx: SimContext, person: Worker) -> bool:
    """On duty now: in their shift, out of their gaps, and not absent."""
    return ctx.disruptions.worker_available(person.id, person.role, person.equipment, ctx.now)


def _in_hand(post) -> bool:
    """Work under way at a station: an open carton, or a tote at or coming to its port."""
    return isinstance(post, Station) and (any(j is not None for j in post.positions) or post.at_port is not None or bool(post.incoming))


def _stays_on(ctx: SimContext, module: Asrs, person: Worker) -> bool:
    """Past their shift's end, a station operator of the role's last shift stays while released
    work waits, as overtime, so no truck's picking is left for want of a shift."""
    p = ctx.shifts.person(person.id)
    return p is not None and p.last and ctx.now >= p.end and person.role == "GTP_PICKER" and bool(module.backlog)


def _keeps(ctx: SimContext, module: Asrs, post, person: Worker) -> bool:
    """Whether the person posted here works on now."""
    if _on(ctx, person):
        # Moved to decant: back to a station that waits for someone, if one does.
        return not (isinstance(post, Decant) and person.role != "DECANTER" and module.station_waits())
    if ctx.shifts.on_shift(person.id, ctx.now):
        return False  # a gap or an absence: back later
    # The shift is over: a station's operator finishes what is in hand, and the last shift
    # stays for released work.
    if isinstance(post, Station):
        return _in_hand(post) or _stays_on(ctx, module, person)
    # A decant station's operator fills the totes already called to it, unless someone on duty
    # is free to take over, and no more are called (`_feeds`). With no one to take over for the
    # rest of the day, decant stops: what it leaves is a night shift's.
    return (bool(post.at_work) or post.pipeline > 0) and not any(
        w.id not in module.post_of and _on(ctx, w) and (w.role == "DECANTER" or ctx.shifts.moves) for w in module.people
    )


def _feeds(ctx: SimContext, module: Asrs, dec: Decant) -> bool:
    """Whether empty totes may be called to a decant station: always without shifts; on a day
    of shifts, while whoever works it is within their shift, or with no one there, while
    someone can still come to it today. A tote called to a station no one will work again
    would wait on the loop for good."""
    if not module.posted:
        return True
    person = dec.operator
    if person is not None and ctx.shifts.on_shift(person.id, ctx.now):
        return True
    if person is not None:
        return False  # finishing what is in hand past the end of their shift
    return any(
        ctx.disruptions.available_from(w.id, w.role, w.equipment, ctx.now) < shifts_mod.FOREVER
        for w in module.people if w.role == "DECANTER" or ctx.shifts.moves
    )


def _may_open(ctx: SimContext, module: Asrs, st: Station) -> bool:
    """Whether the station may open a carton: someone on duty works it, or the last shift's
    operator staying on for released work."""
    if not module.posted:
        return True
    person = st.operator
    if person is None:
        return False
    # A break due: the open cartons are finished first and no new one is opened.
    return (_on(ctx, person) and not ctx.shifts.due(person.id, ctx.now)) or _stays_on(ctx, module, person)


def _presence(ctx: SimContext, post: Station | Decant, present: bool) -> None:
    if post.present == present:
        return
    post.present = present
    ctx.log.emit(
        ts=ctx.now, type="ASRS_STAFF", actor_id=post.operator.id, refs={},
        to_loc=post.id, payload={"present": present},
    )


def _release(ctx: SimContext, module: Asrs, post) -> None:
    """The person posted here leaves the post: for a gap, at the end of their shift, for a
    station that waits for them, or with nothing left to do here."""
    person = post.operator
    _presence(ctx, post, False)
    post.operator = None
    module.post_of.pop(person.id, None)
    # A walk here not yet booked on a task, and a wait at a station, are the leaver's: the next
    # person's walk and wait start when they come.
    post.walk_ms = 0
    if isinstance(post, Station):
        post.ready, post.waited = None, 0
    back = ctx.disruptions.available_from(person.id, person.role, person.equipment, ctx.now)
    if ctx.now < back < shifts_mod.FOREVER:
        ctx.env.timeout(back - ctx.now).callbacks.append(lambda _: _assign(ctx, module))
    _assign(ctx, module)


def _assign(ctx: SimContext, module: Asrs) -> None:
    """Post whoever is on duty to the posts that wait for someone. Stations first, each the
    nearest free station operator. Then decant work that waits: a free decanter, or one
    standing at a decant station with nothing in work, or, on a day that moves people, a free
    station operator when no station waits. Last, a decanter at no post stands at a free decant
    station, which decants ahead."""
    free = [w for w in module.people if w.id not in module.post_of and _on(ctx, w)]
    locs = ctx.fac.locations

    def near(post):
        x, _, z = locs[post.id].pos
        return lambda w: (abs(locs[w.at].pos[0] - x) + abs(locs[w.at].pos[2] - z), w.id)

    def spare(w: Worker) -> bool:
        # At a decant station with nothing in work, and there: not still walking to it.
        post = module.post_of.get(w.id)
        return isinstance(post, Decant) and not post.busy and not post.at_work and _on(ctx, w) and w.free_at <= ctx.now

    waiting = lambda post: post.operator is None and post.staff is not None and not post.staff.triggered  # noqa: E731
    for st in sorted(module.stations, key=lambda st: -st.index):
        cand = [w for w in free if w.role == "GTP_PICKER"]
        if cand and waiting(st):
            w = min(cand, key=near(st))
            free.remove(w)
            st.operator, module.post_of[w.id] = w, st
            st.staff.succeed()
    for dec in module.decants:
        if not waiting(dec):
            continue
        cand = [w for w in free if w.role == "DECANTER"] or [w for w in module.people if w.role == "DECANTER" and spare(w)]
        if not cand and ctx.shifts.moves and not module.station_waits():
            cand = [w for w in free if w.role == "GTP_PICKER"]
        if cand:
            w = min(cand, key=near(dec))
            if w in free:
                free.remove(w)
            else:
                # Taken from a decant station with nothing in work: as at a release, a walk
                # there not yet booked on a task is the leaver's.
                left = module.post_of[w.id]
                _presence(ctx, left, False)
                left.operator, left.walk_ms = None, 0
            dec.operator, module.post_of[w.id], dec.since = w, dec, ctx.now
            dec.staff.succeed()
    for dec in module.decants:
        cand = [w for w in free if w.role == "DECANTER"]
        if dec.operator is None and cand:
            w = min(cand, key=near(dec))
            free.remove(w)
            dec.operator, module.post_of[w.id], dec.since = w, dec, ctx.now
            dec.poke()


def _man(ctx: SimContext, module: Asrs, post):
    """A process step: someone on duty at the post, walked there. Without shifts the post's own
    operator always is."""
    if not module.posted:
        return
    env = ctx.env
    while True:
        person = post.operator
        if person is not None:
            if _keeps(ctx, module, post, person):
                break
            _release(ctx, module, post)
            # Someone free may have been posted here as the post was let go.
            continue
        post.staff = env.event()
        _assign(ctx, module)
        if not post.staff.triggered:
            yield post.staff
        post.staff = None
    if person.at != post.id:
        src = person.at
        walk = yield from ctx.go(lambda t: ctx.move(src, post.id, person.speed, at=t, who=person))
        ctx.log.emit(
            ts=walk.start, type="PICK_MOVE", actor_id=person.id, refs={}, from_loc=src, to_loc=post.id,
            dur_ms=walk.dur_ms,
            payload={**walk.motion, "pickType": "EACH", "role": "GTP_PICKER" if isinstance(post, Station) else "DECANTER", "equipment": None},
        )
        person.at = post.id
        post.walk_ms += walk.dur_ms
        person.free_at = max(person.free_at, walk.start + walk.dur_ms)
        if walk.start + walk.dur_ms > ctx.now:
            yield env.timeout(walk.start + walk.dur_ms - ctx.now)
        person.free_at = max(person.free_at, ctx.now)
    _presence(ctx, post, True)


def _busy_until(module: Asrs, post, until: int) -> None:
    """On a day of shifts, whoever works the post is at work until ``until``: no break of theirs
    starts inside it (`Shifts._busy`)."""
    if module.posted and post.operator is not None:
        post.operator.free_at = max(post.operator.free_at, until)


def _walked(post) -> int:
    """The walk to the post not yet booked, for the task now booked there."""
    ms, post.walk_ms = post.walk_ms, 0
    return ms


# -- release ----------------------------------------------------------------------------------


def cartonize(lines: list[tuple[object, int]], skus: dict, cfg) -> list[list[tuple[object, int]]]:
    """An order's allocated lines as cartons, by the carton's cube, weight and line count,
    in line order. A line too big for what is left of a carton starts the next; one too big
    for a whole carton is split."""
    out: list[list[tuple[object, int]]] = []
    cur: list[tuple[object, int]] = []
    litres = kg = 0.0
    for line, qty in lines:
        sku = skus[line.sku]
        each_l, each_kg = max(0.001, unit_litres(sku)), max(0.001, sku.weight)
        left = qty
        while left > 0:
            room = int(min((cfg.carton_litres - litres) / each_l, (cfg.carton_kg - kg) / each_kg) + 1e-9)
            if cur and (room < min(left, max(1, int(min(cfg.carton_litres / each_l, cfg.carton_kg / each_kg)))) or len(cur) >= cfg.carton_lines):
                out.append(cur)
                cur, litres, kg = [], 0.0, 0.0
                continue
            take = max(1, min(left, room))
            cur.append((line, take))
            litres += take * each_l
            kg += take * each_kg
            left -= take
    if cur:
        out.append(cur)
    return out


def release(ctx: SimContext, *, orders, lines_of: dict, wave_id: str, at: int) -> None:
    """A wave's each lines to the module: allocated, cartonized, and on its backlog."""
    module: Asrs = ctx.asrs
    env = ctx.env
    if module.waves_left is not None:
        module.waves_left -= 1
    jobs: list[CartonJob] = []
    for order in orders:
        # Allocated now: its demand is no longer only planned.
        module.planned.pop(order.id, None)
    for order in orders:
        allocated: list[tuple[object, int]] = []
        for line in lines_of.get(order.id, []):
            # The warehouse system allocates against what the module holds, as it would
            # against any location. What is not there is short at release.
            take = min(line.qty, max(0, ctx.on_hand_final(STORAGE, line.sku)))
            if take <= 0:
                ctx.log.emit(
                    ts=at, type="PICK_CONFIRM",
                    refs={"orderId": order.id, "orderLineId": line.id, "waveId": wave_id, "sku": line.sku},
                    from_loc=STORAGE,
                    payload={
                        "qty": 0, "pickType": "EACH", "service": order.service, "travelMs": 0, "handleMs": 0,
                        "queueMs": 0, "waitMs": 0, "exception": "SHORT_PICK", "cause": _short_cause(ctx, line.sku, at),
                    },
                )
                continue
            ctx.allocate(STORAGE, line.sku, take)
            module.line_left[line.id] = take
            module.line_short[line.id] = line.qty - take
            if take < line.qty and config.active().world.demand.cycle_stock:
                module.line_cause[line.id] = _short_cause(ctx, line.sku, at)
            allocated.append((line, take))
        cartons = cartonize(allocated, ctx.master.skus, module.cfg)
        for content in cartons:
            job = CartonJob(
                lpn=ctx.lpn("CTN"), order=order, wave_id=wave_id, picks=[], released=at,
                due=order.ship_by, done=env.event(),
            )
            job.picks = [Pick(job, line, qty) for line, qty in content]
            jobs.append(job)
        if ctx.trucks is not None:
            # Its truck now knows how many of its cartons this store's order makes.
            ctx.trucks.released_order(order.id, len(cartons))
    module.backlog.extend(jobs)
    module.backlog.sort(key=_urgency)
    if jobs:
        ctx.tasks.append(env.all_of([job.done for job in jobs]))
    _trigger(ctx, module)
    for st in module.stations:
        st.poke()


def _short_cause(ctx: SimContext, sku: str, at: int) -> str:
    """Why a line found the module short: on a day of cycle stock, whether the building held
    the SKU elsewhere (`flows/restock.py::short_cause`); on any other day, as it always read."""
    if not config.active().world.demand.cycle_stock:
        return "no stock in the module"
    from flows import restock

    return restock.short_cause(ctx, sku, STORAGE, at, shuttle=True)


def decant_for(ctx: SimContext, orders) -> None:
    """Decant on demand for a truck next in line (``policy.asrs.demand_decant``): each SKU its
    orders take more of than the module holds goes to the front of decant, the truck leaving
    first going first. What it takes counts with what the trucks planned before it and not yet
    released take, since they will be allocated first. Its case lots waiting at receiving or
    its pallet already called move up; with neither, or with less on its way than is wanted, a
    pallet is called from reserve; with no stock in the building yet, its lots go to the front
    when they land (`receive_lots`)."""
    module: Asrs = ctx.asrs
    need: dict[str, int] = {}
    for order in orders:
        mine: dict[str, int] = {}
        for line in order.lines:
            if line.pick_type == "EACH":
                mine[line.sku] = mine.get(line.sku, 0) + line.qty
                need[line.sku] = need.get(line.sku, 0) + line.qty
        module.planned[order.id] = mine
    if not need:
        return
    ahead: dict[str, int] = {}
    for mine in module.planned.values():
        for sku_id, qty in mine.items():
            if sku_id in need:
                ahead[sku_id] = ahead.get(sku_id, 0) + qty
    due = min(order.ship_by for order in orders)
    rank = round(-1.0 + (due - demand_mod.WINDOW_START) / 1e9, 4)
    moved = False
    for sku_id in sorted(need):
        qty = ahead[sku_id]
        if ctx.on_hand_final(STORAGE, sku_id) >= qty:
            continue
        held = module.wanted.get(sku_id)
        module.wanted[sku_id] = (min(rank, held[0]) if held else rank, qty)
        moved |= _to_front(ctx, module, sku_id)
    if moved:
        heapq.heapify(module.decant_jobs)
        for dec in module.decants:
            dec.poke()


def _to_front(ctx: SimContext, module: Asrs, sku_id: str) -> bool:
    """Put a wanted SKU's decant at its place: the jobs that carry it, or a pallet called."""
    rank = module.wanted[sku_id][0]
    found = False
    for i, job in enumerate(module.decant_jobs):
        carries = job[1] == sku_id if len(job) == 4 else any(lot.sku == sku_id for lot in job[5][1])
        if carries:
            found = True
            if job[0] > rank:
                module.decant_jobs[i] = (rank, *job[1:])
    if found:
        return True
    if ctx.on_hand_final(STORAGE, sku_id) + module.inbound.get(sku_id, 0) >= module.wanted[sku_id][1]:
        # Enough on its way to a decant station already.
        return False
    slot = ctx.master.slot_of_sku.get(sku_id)
    source = next((rid for rid in slot.reserve_ids if ctx.on_hand_final(rid, sku_id) > 0), None) if slot else None
    if source is None:
        return False
    qty = ctx.on_hand_final(source, sku_id)
    ctx.allocate(source, sku_id, qty)
    module.inbound[sku_id] = module.inbound.get(sku_id, 0) + qty
    module.decant_jobs.append((rank, sku_id, source, qty))
    return True


def _rank(module: Asrs, sku_id: str, days: float) -> float:
    """A decant job's place: its days of cover, or its place on demand if a truck wants it."""
    wanted = module.wanted.get(sku_id)
    return min(days, wanted[0]) if wanted else days


def _cover(ctx: SimContext, module: Asrs, sku_id: str) -> float:
    """Stock in the module, less what released work will take, plus what is on its way."""
    return ctx.on_hand_final(STORAGE, sku_id) + module.inbound.get(sku_id, 0)


def _ahead_fits(ctx: SimContext, dec):
    """With labour standards and shifts: whether a pallet decant ahead would call can be brought
    and decanted at the standard before the station's decanter goes home, so no pallet called
    ahead is left on the station overnight. None (anything fits) otherwise."""
    std = standards_mod.of(ctx)
    person = ctx.shifts.person(dec.operator.id) if (std is not None and ctx.shifts is not None and dec.operator is not None) else None
    if person is None:
        return None
    left = person.end - ctx.now
    skus = ctx.master.skus
    return lambda sku_id, qty: std.ms("replen_to_decant") + std.ms("decant_case", -(-qty // skus[sku_id].units_per_case)) <= left


def _trigger(ctx: SimContext, module: Asrs, *, days: float | None = None, limit: int | None = None, fits=None) -> bool:
    """Call a pallet from reserve for every SKU below its trigger: stock in the module, less
    what released work will take, plus what is already on its way, under so many days of
    forecast. The most exposed SKU is decanted first.

    Decant ahead (`_decant`) asks with its own cover, ``days``, for at most ``limit`` pallets,
    the least covered first, of those ``fits(sku, qty)`` allows. Returns whether any pallet was
    called."""
    master = ctx.master
    called = False
    threshold = module.cfg.trigger_days if days is None else days
    candidates = []
    for sku_id in sorted(master.slot_of_sku):
        slot = master.slot_of_sku[sku_id]
        if slot.face_type != "ASRS":
            continue
        forecast = master.forecast.get(sku_id, 0.0)
        cover = _cover(ctx, module, sku_id)
        wanted = module.wanted.get(sku_id)
        if cover >= threshold * forecast and not (wanted and cover < wanted[1]):
            continue
        source = next((rid for rid in slot.reserve_ids if ctx.on_hand_final(rid, sku_id) > 0), None)
        if source is None:
            continue
        if limit is not None:
            candidates.append((_rank(module, sku_id, cover / forecast if forecast > 0 else 0.0), sku_id, source))
            continue
        qty = ctx.on_hand_final(source, sku_id)
        # Committed now, so the next wave's trigger does not call the same pallet again.
        ctx.allocate(source, sku_id, qty)
        module.inbound[sku_id] = module.inbound.get(sku_id, 0) + qty
        days = _rank(module, sku_id, cover / forecast if forecast > 0 else 0.0)
        heapq.heappush(module.decant_jobs, (round(days, 4), sku_id, source, qty))
        called = True
    if fits is not None:
        candidates = [c for c in candidates if fits(c[1], ctx.on_hand_final(c[2], c[1]))]
    for cover_days, sku_id, source in sorted(candidates)[: limit or 0]:
        qty = ctx.on_hand_final(source, sku_id)
        ctx.allocate(source, sku_id, qty)
        module.inbound[sku_id] = module.inbound.get(sku_id, 0) + qty
        heapq.heappush(module.decant_jobs, (round(cover_days, 4), sku_id, source, qty))
        called = True
    if called:
        for dec in module.decants:
            dec.poke()
    return called


def receive_lots(ctx: SimContext, spot: str, lots: list, at: int) -> None:
    """A mixed pallet of cases lands on its receiving spot at ``at``: it waits there for a
    decant station, which takes it in its turn with the pallets called from reserve, by the
    days of cover of its least covered lot (the shuttle study's new day)."""
    module: Asrs = ctx.asrs
    env = ctx.env

    def land():
        if at > env.now:
            yield env.timeout(at - env.now)
        days = min(
            _rank(module, lot.sku, _cover(ctx, module, lot.sku) / ctx.master.forecast[lot.sku] if ctx.master.forecast.get(lot.sku, 0.0) > 0 else 0.0)
            for lot in lots
        )
        for lot in lots:
            module.inbound[lot.sku] = module.inbound.get(lot.sku, 0) + lot.qty
        module.receipts += 1
        heapq.heappush(
            module.decant_jobs,
            (round(days, 4), lots[0].sku, "", sum(lot.qty for lot in lots), module.receipts, (spot, lots)),
        )
        for dec in module.decants:
            dec.poke()

    env.process(land())


def after_putaway(ctx: SimContext) -> None:
    """A pallet has been put away into reserve on a day of cycle stock: a SKU of the module now
    below its trigger can have it called."""
    module = getattr(ctx, "asrs", None)
    if module is not None:
        _trigger(ctx, module)


# -- a station --------------------------------------------------------------------------------


def _uniform(ctx: SimContext, span: tuple[int, int], key: str) -> int:
    return int(ctx.draw(key).integers(span[0], span[1] + 1))


def _choose(module: Asrs, st: Station) -> int:
    """Where in the backlog the carton a station opens next stands: the most urgent, or among
    the most urgent few the one that shares most SKUs with the totes already called to it."""
    pick = 0
    if module.cfg.affinity and st.incoming:
        coming = {s for pres in st.incoming.values() for s, q, h in zip(pres.tote.skus, pres.tote.qty, pres.tote.held) if q - h > 0}
        best = 0
        for i, job in enumerate(module.backlog[:AFFINITY_WINDOW]):
            shared = sum(1 for p in job.picks if p.line.sku in coming)
            if shared > best:
                best, pick = shared, i
    return pick


def _urgency(job: CartonJob) -> tuple:
    """The backlog's order: due first, then released first."""
    return (job.due, job.released, job.lpn)


def _next_job(module: Asrs, st: Station) -> CartonJob | None:
    """The carton a station opens next, off the backlog."""
    if not module.backlog:
        return None
    return module.backlog.pop(_choose(module, st))


def _plan(ctx: SimContext, module: Asrs, st: Station) -> None:
    """Give every open line at a station a tote: one already called to it that holds the
    SKU, else a stored one the system picks, while the station may call more.

    The carton open longest is given its totes first. Planned by position, the first
    position's carton always had first call on the station's totes, and each carton opened
    into it after that one closed had it again: the last position's carton stood open a
    median 23 minutes and one stood 155, against two and a half minutes in the first, and an
    order shipped two hours late for one carton of its six.

    A line that needs a tote the station may not call yet waits for room, and the lines after
    it still draw on the totes already called. Stopped at the first such line, the planner
    let a tote leave the port holding units a later line there wanted: on one order book 475
    lines were planned only after a tote holding their SKU had left, and 155 of them had that
    same tote fetched back from storage.
    """
    system = module.system
    for job in sorted((j for j in st.positions if j is not None), key=lambda j: (j.opened, j.opened_seq)):
        for pick in job.picks:
            sku = pick.line.sku
            while pick.unplanned > 0:
                pres = next((p for p in st.incoming.values() if p.tote.free(sku) > 0), None)
                if pres is None:
                    if len(st.incoming) >= st.queue:
                        break  # this line waits for room in the station's release window
                    tote = system.source(sku, module.out_load)
                    if tote is None:
                        break  # its stock is out of storage just now, and comes back
                    tote.state = "claimed"
                    pres = Presentation(tote, ctx.now)
                    st.incoming[tote.no] = pres
                    ctx.env.process(_retrieve(ctx, module, tote, st, pres, "retrieve"))
                tote = pres.tote
                comp = next(i for i, s in enumerate(tote.skus) if s == sku and tote.qty[i] - tote.held[i] > 0)
                take = min(pick.unplanned, tote.qty[comp] - tote.held[comp])
                tote.held[comp] += take
                pick.planned += take
                pres.draws.append(Draw(pick, comp, take, ctx.now))
                if not any(q - h for q, h in zip(tote.qty, tote.held)):
                    module.doomed.add(tote.no)


def _operate(ctx: SimContext, module: Asrs, st: Station):
    """A station's operator through the day: open cartons, pick from the tote at the port,
    close what is complete, and wait when there is nothing to do."""
    env = ctx.env
    while True:
        if module.posted and not _in_hand(st) and not module.backlog:
            # A day of shifts, and nothing here to do: the next truck is pulled forward if its
            # route has room, and with none, whoever works the station leaves it, on a day that
            # moves people for other work, or at the end of their shift.
            if ctx.release is not None and None in st.positions:
                ctx.release.starved()
            if module.backlog:
                continue
            if st.operator is not None and (ctx.shifts.moves or not _keeps(ctx, module, st, st.operator)):
                _release(ctx, module, st)
            if module.picking_over():
                module.poke_decants()
            st.wake = env.event()
            yield st.wake
            continue
        # Someone on duty to work it (a day of shifts; without, its own operator always is).
        yield from _man(ctx, module, st)
        opening = _may_open(ctx, module, st)
        worked = False
        if opening and ctx.release is not None and not module.backlog and None in st.positions:
            # A day released by truck: a position free and nothing released to open in it, so
            # the next truck is pulled forward if its route has room (`flows/release.py`).
            ctx.release.starved()
        for position, job in enumerate(st.positions):
            if opening and job is None and module.backlog:
                if st.ready is not None:
                    # Opening a carton is work: the wait stops here, and starts again after.
                    st.waited += ctx.now - st.ready
                    st.ready = None
                yield from _open(ctx, module, st, _next_job(module, st), position)
                worked = True
        _plan(ctx, module, st)
        if st.at_port is not None:
            yield from _serve(ctx, module, st, st.at_port)
            worked = True
        if worked:
            continue
        if st.incoming and st.ready is None:
            st.ready = ctx.now
        if module.picking_over():
            # The last carton is closed: a decant station waiting for an empty tote looks
            # again at whether one can still come.
            module.poke_decants()
        st.wake = env.event()
        yield st.wake


def _open(ctx: SimContext, module: Asrs, st: Station, job: CartonJob, position: int):
    """An erected carton scanned into a station's position for a job."""
    start = ctx.now
    ms = _uniform(ctx, module.times.gtp_open_ms, f"gtp-open:{job.lpn}")
    job.station, job.position = st, position
    job.opened, job.opened_seq = start, ctx.next_id("GTPOPEN")
    st.positions[position] = job
    x, z = st.points["cartons"][position]
    opened = ctx.log.emit(
        ts=start, type="GTP_OPEN", actor_id=st.operator.id,
        refs={"orderId": job.order.id, "waveId": job.wave_id, "lpn": job.lpn},
        to_loc=st.id, dur_ms=ms,
        payload={
            "cartonId": job.lpn, "kind": "CARTON", "station": st.id, "slot": position,
            "pos": [x, ap.COUNTER_Y, z], "service": job.order.service,
            "lines": len(job.picks), "units": sum(p.qty for p in job.picks),
        },
    )
    _busy_until(module, st, ctx.now + ms)
    yield ctx.env.timeout(ms)
    # A walk to the post is the start of the first task there.
    walked = _walked(st)
    ctx.log.ledger(
        id=f"OPN-{job.lpn}", type="CARTON_OPEN", status="DONE", operator_id=st.operator.id,
        wave_id=job.wave_id, sku="", qty=0, lpn=job.lpn, from_loc=st.id, to_loc=st.id,
        zone=ctx.zone_of(st.id), assigned_ts=start - walked, start_ts=start - walked, end_ts=ctx.now,
        travel_ms=walked, handle_ms=ms, event_ids=[opened["id"]],
    )
    st.operator.free_at = ctx.now


def _serve(ctx: SimContext, module: Asrs, st: Station, pres: Presentation):
    """Every line the tote at the port serves, picked into its carton and confirmed; then the
    tote is sent on."""
    env = ctx.env
    tote = pres.tote
    wait = st.waited + (max(0, pres.arrived - st.ready) if st.ready is not None else 0)
    st.ready, st.waited = None, 0
    first = True
    sent = False
    while pres.draws:
        draw = pres.draws.pop(0)
        pick, job, line = draw.pick, draw.pick.job, draw.pick.line
        start = ctx.now
        part = module.line_parts.get(line.id, 0)
        module.line_parts[line.id] = part + 1
        ms = _uniform(ctx, module.times.gtp_pick_ms, f"gtp-pick:{line.id}:{part}") + module.times.gtp_unit_ms * (draw.qty - 1)
        _busy_until(module, st, ctx.now + ms)
        yield env.timeout(ms)
        now = ctx.now
        ctx.allocate(STORAGE, line.sku, -draw.qty)
        ctx.take(STORAGE, line.sku, draw.qty, now)
        tote.qty[draw.comp] -= draw.qty
        tote.held[draw.comp] -= draw.qty
        tote.opened = True
        pick.picked += draw.qty
        job.units += draw.qty
        module.line_left[line.id] -= draw.qty
        last = module.line_left[line.id] == 0
        exception = "SHORT_PICK" if last and module.line_short.get(line.id) else None
        task = f"PCK-{line.id}" if part == 0 else f"PCK-{line.id}.{part}"
        confirm = ctx.log.emit(
            ts=now, type="PICK_CONFIRM", actor_id=st.operator.id,
            refs={
                "orderId": job.order.id, "orderLineId": line.id, "waveId": job.wave_id,
                "sku": line.sku, "lpn": job.lpn, "taskId": task,
            },
            from_loc=STORAGE, to_loc=st.id,
            payload={
                "qty": draw.qty, "pickType": "EACH", "service": job.order.service,
                "station": st.id, "slot": job.position, "tote": tote.id,
                "travelMs": 0, "handleMs": ms, "queueMs": 0,
                # Per tote, never cumulative: the first pick from a tote carries the time its
                # operator stood waiting for it, the rest none.
                "waitMs": wait if first else 0,
                "exception": exception,
                **({"cause": module.line_cause[line.id]} if exception and line.id in module.line_cause else {}),
                # A line drawn from two totes, or split over two cartons, confirms in parts.
                **({} if last else {"part": True}),
            },
        )
        walked = _walked(st)
        ctx.log.ledger(
            id=task, type="PICK", status="SHORT" if exception else "DONE", operator_id=st.operator.id,
            wave_id=job.wave_id, sku=line.sku, qty=draw.qty, order_line_id=line.id, lpn=job.lpn,
            from_loc=STORAGE, to_loc=job.lpn, zone=ctx.zone_of(st.id),
            assigned_ts=min(draw.planned_at, start - walked), start_ts=start - walked, end_ts=now,
            travel_ms=walked, handle_ms=ms, pick_type="EACH", exception=exception, event_ids=[confirm["id"]],
        )
        first = False
        st.operator.free_at = now
        if job.complete():
            # A tote with nothing left to give here goes before the carton is closed, unless the
            # carton to open next has a line for it: the next tote comes into the port while the
            # operator closes and opens. Held through both, 2,161 of 15,156 totes presented on
            # one order book stood at the port with nothing to give, and the operator waited for
            # the exchange after every one.
            # On a day of shifts, only while the station may open one (`_may_open`).
            # The carton to open next is taken off the backlog now, so no other station opens
            # it during the close. Left there, it was opened by another station during the
            # close, and the tote held for it stood at the port through the close and the open
            # with nothing to give: twice on the study's small day of order book 11.
            nxt = _next_job(module, st) if module.backlog and _may_open(ctx, module, st) else None
            if not pres.draws and not (nxt is not None and any(tote.free(p.line.sku) > 0 for p in nxt.picks)):
                _dismiss(ctx, module, st, pres)
                sent = True
            yield from _close(ctx, module, st, job)
            # A position has come free: the next carton opens, and its lines may want the
            # tote still at the port. A break that fell due during the close puts it back.
            if nxt is not None and not _may_open(ctx, module, st):
                module.backlog.append(nxt)
                module.backlog.sort(key=_urgency)
                nxt = None
            if nxt is None and module.backlog and _may_open(ctx, module, st):
                nxt = _next_job(module, st)
            if nxt is not None:
                yield from _open(ctx, module, st, nxt, job.position)
        _plan(ctx, module, st)
    if not sent:
        _dismiss(ctx, module, st, pres)


def _belt_ride(st: Station, lane: dict) -> list[list[float]]:
    """The operator places the carton during close. Conveyor travel starts on the belt."""
    belt = fac_mod.amr_belt_path()
    (_, zb, top), (_, zs, sort_top) = belt[0], belt[-1]
    sx = st.points["x"]
    points = [(sx, zb, top), *[p for p in belt[1:-1] if p[0] > sx or p[1] != zb], (lane["x"], zs, sort_top)]
    return [
        [round(px, 3), round(h + amr_flow.CARTON_RIDE, 3), round(pz, 3)] for px, pz, h in points
    ]


def _close(ctx: SimContext, module: Asrs, st: Station, job: CartonJob):
    """A complete carton closed and set on the takeaway belt; from there it is the building's."""
    env = ctx.env
    start = ctx.now
    ms = _uniform(ctx, module.times.gtp_close_ms, f"gtp-close:{job.lpn}")
    _busy_until(module, st, ctx.now + ms)
    yield env.timeout(ms)
    now = ctx.now
    refs = {"orderId": job.order.id, "waveId": job.wave_id, "lpn": job.lpn}
    closed = ctx.log.emit(
        ts=now, type="CARTONIZE", actor_id=st.operator.id, refs=refs, to_loc=st.id,
        payload={
            "cartonId": job.lpn, "cartonDims": CARTON_DIMS, "kind": "CARTON",
            "service": job.order.service, "qty": job.units, "station": st.id, "slot": job.position,
            "modeledHandoff": "counter-to-belt",
        },
    )
    k, lane, pallet = amr_flow._sorter(ctx, job.order)
    path = _belt_ride(st, lane)
    ride_ms = int(round(amr_flow._length(path) / config.active().policy.physics.conveyor_speed * 1000))
    ctx.log.emit(
        ts=now, type="CONVEY", actor_id=job.lpn, refs=refs, from_loc=st.id, to_loc=pallet.loc_id,
        dur_ms=ride_ms, payload={"path": path, "kind": "CARTON", "service": job.order.service, "qty": job.units},
    )
    litres, kg = pallet_mod.contents(ctx.master.skus, [(p.line.sku, p.picked) for p in job.picks])
    ctx.tasks.append(env.process(amr_flow._build(
        ctx, k=k, lane=lane, pallet=pallet, carton={"lpn": job.lpn}, job=job, units=job.units,
        kg=kg, litres=pallet_mod.carton_cube(litres),
        arrive=now + ride_ms, palletize=module.pack_line.palletize,
    )))
    ctx.log.ledger(
        id=f"CLS-{job.lpn}", type="CARTON_CLOSE", status="DONE", operator_id=st.operator.id,
        wave_id=job.wave_id, sku="", qty=job.units, lpn=job.lpn, from_loc=st.id, to_loc=pallet.loc_id,
        zone=ctx.zone_of(st.id), assigned_ts=start, start_ts=start, end_ts=now,
        travel_ms=0, handle_ms=ms, event_ids=[closed["id"]],
    )
    st.positions[job.position] = None
    st.operator.free_at = now
    job.done.succeed()


def _dismiss(ctx: SimContext, module: Asrs, st: Station, pres: Presentation) -> None:
    """Send the tote at a station's port on: to another station with a line waiting on it, to
    decant if it is empty and decant wants totes, or back into storage. It leaves the port
    when the station's out leg has a place for it."""
    env = ctx.env
    tote = pres.tote
    del st.incoming[tote.no]
    st.at_port = None
    module.doomed.discard(tote.no)
    if not tote.empty():
        for other in module.stations:
            if other is st or len(other.incoming) >= other.queue:
                continue
            if any(p.unplanned > 0 and tote.free(p.line.sku) > 0 for job in other.positions if job for p in job.picks):
                nxt = Presentation(tote, ctx.now)
                other.incoming[tote.no] = nxt
                env.process(_ride(ctx, module, tote, st, pres, other, nxt, "transfer"))
                _plan(ctx, module, other)
                return
        env.process(_put_away(ctx, module, tote, st, pres.head, pres.place, "return"))
        return
    dec = module.wanting()
    if dec is not None:
        dec.need -= 1
        dec.pipeline += 1
        env.process(_ride(ctx, module, tote, st, pres, dec, None, "empty"))
    else:
        module.returning += 1
        env.process(_put_away(ctx, module, tote, st, pres.head, pres.place, "return"))


# -- a tote's trips ---------------------------------------------------------------------------


def _tote_refs(module: Asrs, tote: Tote) -> dict:
    sku = module.system.lead(tote)
    return {"lpn": tote.id, **({"sku": sku} if sku else {})}


def _tote_view(module: Asrs, tote: Tote) -> dict:
    return {"kind": "TOTE", "cls": module.system.view_class(tote), "fill": round(tote.fill(), 2)}


def _retrieve(ctx: SimContext, module: Asrs, tote: Tote, dest, pres: Presentation | None, kind: str):
    """A stored tote to a station or to decant: its shuttle fetches it to the front of its
    aisle, the lift takes it down when its destination has a place for it, and the loop
    carries it there. One ``ASRS_MOVE``, written when the tote arrives."""
    env, g, cfg, system = ctx.env, module.g, module.cfg, module.system
    aisle, _, level, _, _ = ap.position_of(g, tote.pos)
    module.out_load[aisle] += 1
    buffer = module.out_buf[aisle][level].request()
    yield buffer
    shuttle = module.shuttle[aisle][level].request()
    yield shuttle

    # Where it stands now: it may have been set aside for another tote while it waited.
    index = tote.pos
    _, _, _, pos, depth = ap.position_of(g, index)
    t0 = ctx.now
    xc, y, zf = g["aisle_xs"][aisle], ap.level_y(level), g["z"]["buffer"]
    px, _, pz = ap.position_xyz(g, index)

    def run(a: float, b: float) -> int:
        return ap.travel_ms(abs(b - a), cfg.shuttle_speed, cfg.shuttle_accel)

    trip = Trip((px, y, pz), t0)
    t = t0 + run(zf, pz)
    legs = [(t0, zf), (t, pz)]
    ahead = system.blocker(tote)
    if ahead is not None and ahead.state in ("stored", "claimed"):
        # A tote of another SKU stands in front of it: the shuttle sets that one aside first,
        # in the nearest free position on its own level. Every level keeps one (asrs_system).
        to = system.aside(ahead)
        bx, _, bz = ap.position_xyz(g, ahead.pos)
        nx, _, nz = ap.position_xyz(g, to)
        loaded = t + cfg.shuttle_transfer_ms
        there = loaded + run(bz, nz)
        put = there + cfg.shuttle_transfer_ms + (cfg.shuttle_deep_ms if to % 2 else 0)
        aside = Trip((bx, y, bz), t0)
        aside.hold(t)
        aside.to((xc, y, bz), loaded)
        aside.to((xc, y, nz), there)
        aside.to((nx, y, nz), put)
        was = system.take(ahead)
        system.put(ahead, to)
        ctx.log.emit(
            ts=t0, type="ASRS_MOVE", actor_id=ahead.id, refs=_tote_refs(module, ahead),
            from_loc=STORAGE, to_loc=STORAGE, dur_ms=aside.end - t0,
            payload={**aside.motion(), **_tote_view(module, ahead), "trip": "relocate", "pos": was, "to": to},
        )
        t = put + run(nz, pz)
        legs += [(loaded, pz), (there, nz), (put, nz), (t, pz)]
    system.take(tote, force=True)
    tote.state = "out"
    on = t + cfg.shuttle_transfer_ms + (cfg.shuttle_deep_ms if depth else 0)
    front = on + run(pz, zf)
    lx = ap.lift_x(g, aisle, "out")
    buffered = front + cfg.shuttle_transfer_ms
    trip.hold(t)
    trip.to((xc, y, pz), on)
    trip.to((xc, y, zf), front)
    trip.to((lx, y, zf), buffered)
    legs += [(on, pz), (front, zf)]
    yield env.timeout(buffered - ctx.now)
    module.shuttle[aisle][level].release(shuttle)

    # The lift: up to the level, the tote across from its buffer, and down to the foot.
    lift = module.out_lift[aisle].request()
    yield lift
    l0 = ctx.now
    rise = ap.travel_ms(ap.lift_rise(level), cfg.lift_speed, cfg.lift_accel)
    lz = g["z"]["lift"]
    up = l0 + rise
    loaded = up + cfg.lift_transfer_ms
    down = loaded + rise
    trip.hold(up)
    trip.to((lx, y, lz), loaded)
    trip.to((lx, ap.CONV_Y, lz), down)
    yield env.timeout(loaded - ctx.now)
    module.out_buf[aisle][level].release(buffer)
    yield env.timeout(down - ctx.now)
    # Off the lift when its spur has a place; the lift stands with the tote until then.
    spur = module.out_spur[aisle]
    ticket = spur.ticket()
    yield ticket
    env.process(_after(env, cfg.lift_transfer_ms, lambda: module.out_lift[aisle].release(lift)))
    module.out_load[aisle] -= 1
    held = yield from spur.enter(trip, cfg.conveyor_speed)
    merge = f"MO{aisle}"
    phase = yield from _join(
        ctx, module, trip, spur, held, ticket, module.ring, module.ring_at[merge], module.nodes[merge],
        limit=module.ring_limit,
    )
    laps = 0
    if isinstance(dest, Station):
        head, place, laps = yield from _round(ctx, module, trip, phase, merge, dest.entry, dest.lane)
    else:
        head, place = yield from _to_decant(ctx, module, trip, phase, merge, dest)
    ctx.log.emit(
        ts=t0, type="ASRS_MOVE", actor_id=tote.id, refs=_tote_refs(module, tote),
        from_loc=STORAGE, to_loc=dest.id, dur_ms=trip.end - t0,
        payload={
            **trip.motion(), **_tote_view(module, tote), "trip": kind, "pos": index,
            "sh": {"a": aisle, "l": level, "t": [a - t0 for a, _ in legs], "z": [b for _, b in legs]},
            "lf": {"a": aisle, "k": "out", "t": [l0 - t0, up - t0, loaded - t0, down - t0], "y": [ap.CONV_Y, y, y, ap.CONV_Y]},
            **({"laps": laps} if laps else {}),
        },
    )
    dest.arrive(ctx, tote, pres, head, place)


def _join(ctx: SimContext, module: Asrs, trip: Trip, lane: Lane, held, ticket, belt: Belt, at: float,
          point: tuple[float, float], limit: int | None = None):
    """A tote at the head of a line onto a belt that does not stop: it stands until a gap is
    coming, and frees its place as it moves off. Returns its phase on the belt."""
    env = ctx.env
    hx, hz = lane.places[0]
    lead = int(round((abs(point[0] - hx) + abs(point[1] - hz)) / module.cfg.conveyor_speed * 1000))
    while True:
        when = belt.slot(at, ctx.now + lead) if limit is None or len(belt.phases) < limit else None
        if when is not None:
            break
        yield belt.wait()
    phase = belt.join(at, when)
    if when - lead > ctx.now:
        yield env.timeout(when - lead - ctx.now)
    lane.leave(held, ticket)
    trip.hold(ctx.now)
    trip.to((point[0], ap.CONV_Y, point[1]), when)
    yield env.timeout(when - ctx.now)
    return phase


def _round(ctx: SimContext, module: Asrs, trip: Trip, phase: float, origin: str, node: str, lane: Lane):
    """Round the loop from the point a tote joined it at to the line it is bound for, and
    into that line. A tote that finds the line full rides round again, as a real one does.
    Returns its hold on the line's head, its ticket, and how many times it went round."""
    env, g, ring, speed = ctx.env, module.g, module.ring, module.cfg.conveyor_speed
    a, b = module.ring_at[origin], module.ring_at[node]
    start = trip.end
    first = ((b - a) % ring.length) / speed * 1000.0
    lap = ring.length / speed * 1000.0
    trip.ride(ap.ring_path(g, a, b), start, speed)
    laps = 0
    while True:
        # From the join, never from the lap before: a tote's place on the belt does not drift.
        arrive = start + int(round(first + laps * lap))
        trip.times[-1] = arrive
        if arrive > ctx.now:
            yield env.timeout(arrive - ctx.now)
        if lane.open():
            break
        laps += 1
        trip.ride(ap.ring_path(g, b, b), arrive, speed)
    ring.leave(phase)
    ticket = lane.ticket()
    held = yield from lane.enter(trip, speed)
    return held, ticket, laps


def _to_decant(ctx: SimContext, module: Asrs, trip: Trip, phase: float, origin: str, dec: Decant):
    """Round the loop to its north-east corner, up decant's trunk, and onto a station's
    siding. Decant calls only as many totes as a siding holds, so there is always a place.
    Returns the tote's hold on the work position and its ticket."""
    env, g, ring, trunk, speed = ctx.env, module.g, module.ring, module.trunk, module.cfg.conveyor_speed
    arrive = trip.ride(ap.ring_path(g, module.ring_at[origin], module.ring_at["NE"]), trip.end, speed)
    yield env.timeout(arrive - ctx.now)
    ring.leave(phase)
    # Totes come off the loop already a pitch apart, and nothing else joins the trunk here.
    on = trunk.join(0.0, arrive)
    at = module.trunk_at[dec.entry]
    arrive = trip.ride(ap.trunk_path(g, 0.0, at), arrive, speed)
    yield env.timeout(arrive - ctx.now)
    trunk.leave(on)
    if not dec.lane.open():
        raise RuntimeError(f"{dec.id}'s siding is full, and a tote was called to it")
    ticket = dec.lane.ticket()
    held = yield from dec.lane.enter(trip, speed)
    return held, ticket


def _leave_port(ctx: SimContext, module: Asrs, st: Station, head, ticket):
    """The tote at a station's port back to the loop: onto the out leg when it has a place,
    which frees the port as the tote starts to move, up the leg, and onto the loop when a gap
    is coming. Returns its trip and its phase on the loop."""
    env, speed = ctx.env, module.cfg.conveyor_speed
    out = st.out_lane.ticket()
    yield out
    x, z = st.points["port"]
    trip = Trip((x, ap.CONV_Y, z), ctx.now)
    st.lane.leave(head, ticket)
    held = yield from st.out_lane.enter(trip, speed)
    phase = yield from _join(
        ctx, module, trip, st.out_lane, held, out, module.ring, module.ring_at[st.merge], module.nodes[st.merge],
    )
    return trip, phase


def _leave_decant(ctx: SimContext, module: Asrs, dec: Decant, head, ticket):
    """A filled tote from a decant station's work position back to the loop: onto the siding's
    foot, onto the trunk when a gap is coming and the line back to the loop has a place for
    it, down the trunk, along that line, and onto the loop at its south-east corner. Returns
    its trip and its phase on the loop."""
    env, g, trunk, speed = ctx.env, module.g, module.trunk, module.cfg.conveyor_speed
    foot = dec.foot.ticket()
    yield foot
    x, z = dec.points["work"]
    trip = Trip((x, ap.CONV_Y, z), ctx.now)
    dec.lane.leave(head, ticket)
    dec.pipeline -= 1
    module.feed(dec)
    if module.picking_over():
        dec.poke()
    held = yield from dec.foot.enter(trip, speed)
    back = module.back.ticket()
    yield back
    at = module.trunk_at[dec.merge]
    phase = yield from _join(ctx, module, trip, dec.foot, held, foot, trunk, at, module.nodes[dec.merge])
    arrive = trip.ride(ap.trunk_path(g, at, module.trunk_at["BS"]), trip.end, speed)
    yield env.timeout(arrive - ctx.now)
    trunk.leave(phase)
    held = yield from module.back.enter(trip, speed)
    phase = yield from _join(
        ctx, module, trip, module.back, held, back, module.ring, module.ring_at["SE"], module.nodes["SE"],
    )
    return trip, phase


def _ride(ctx: SimContext, module: Asrs, tote: Tote, st: Station, pres: Presentation, dest,
          nxt: Presentation | None, kind: str):
    """A tote from a station's port straight to another station, or empty to decant."""
    trip, phase = yield from _leave_port(ctx, module, st, pres.head, pres.place)
    laps = 0
    if isinstance(dest, Station):
        head, place, laps = yield from _round(ctx, module, trip, phase, st.merge, dest.entry, dest.lane)
    else:
        head, place = yield from _to_decant(ctx, module, trip, phase, st.merge, dest)
    ctx.log.emit(
        ts=trip.start, type="ASRS_MOVE", actor_id=tote.id, refs=_tote_refs(module, tote),
        from_loc=st.id, to_loc=dest.id, dur_ms=trip.end - trip.start,
        payload={**trip.motion(), **_tote_view(module, tote), "trip": kind, **({"laps": laps} if laps else {})},
    )
    dest.arrive(ctx, tote, nxt, head, place)


def _put_away(ctx: SimContext, module: Asrs, tote: Tote, origin, head, ticket, kind: str):
    """A tote from a station's port or a decant station into storage: round the loop to an
    aisle's lift, up to a level, and along it on the shuttle to the position the slotting
    rule in force gives it. The aisle is chosen as the tote leaves, and the room it was chosen
    for is held from then until the tote arrives: a store made in between cannot take it."""
    env, g, cfg, system = ctx.env, module.g, module.cfg, module.system
    aisle = system.aisle_for(tote, module.in_load)
    if aisle is None:
        raise RuntimeError("the shuttle system is full: no aisle has a free position")
    held_level = system.hold(aisle)
    module.in_load[aisle] += 1
    tote.state = "out"
    if isinstance(origin, Station):
        trip, phase = yield from _leave_port(ctx, module, origin, head, ticket)
        joined = origin.merge
    else:
        trip, phase = yield from _leave_decant(ctx, module, origin, head, ticket)
        joined = "SE"
    spur = module.in_lane[aisle]
    head, ticket, laps = yield from _round(ctx, module, trip, phase, joined, f"DI{aisle}", spur)

    system.release(aisle, held_level)
    index = system.choose(tote, aisle)
    if index is None:
        raise RuntimeError(f"aisle {aisle} filled while a tote was on its way to it")
    system.put(tote, index)
    tote.state = "inbound"
    _, _, level, _, depth = ap.position_of(g, index)
    buffer = module.in_buf[aisle][level].request()
    yield buffer
    lift = module.in_lift[aisle].request()
    yield lift
    l0 = ctx.now
    lx, y = ap.lift_x(g, aisle, "in"), ap.level_y(level)
    lz, zf = g["z"]["lift"], g["z"]["buffer"]
    rise = ap.travel_ms(ap.lift_rise(level), cfg.lift_speed, cfg.lift_accel)
    loaded = l0 + cfg.lift_transfer_ms
    up = loaded + rise
    off = up + cfg.lift_transfer_ms
    # Off the head of the spur onto the lift at the conveyor's own speed, which frees the head
    # as the tote starts to move; the rest of the transfer it stands on the platform.
    spur.leave(head, ticket)
    trip.ride([(lx, lz)], l0, cfg.conveyor_speed)
    trip.hold(loaded)
    trip.to((lx, y, lz), up)
    trip.to((lx, y, zf), off)
    yield env.timeout(off - ctx.now)
    env.process(_after(env, rise, lambda: module.in_lift[aisle].release(lift)))
    module.in_load[aisle] -= 1

    shuttle = module.shuttle[aisle][level].request()
    yield shuttle
    s0 = ctx.now
    xc = g["aisle_xs"][aisle]
    px, _, pz = ap.position_xyz(g, index)
    go = ap.travel_ms(abs(pz - zf), cfg.shuttle_speed, cfg.shuttle_accel)
    on = s0 + cfg.shuttle_transfer_ms
    there = on + go
    put = there + cfg.shuttle_transfer_ms + (cfg.shuttle_deep_ms if depth else 0)
    trip.hold(s0)
    trip.to((xc, y, zf), on)
    trip.to((xc, y, pz), there)
    trip.to((px, y, pz), put)
    yield env.timeout(on - ctx.now)
    module.in_buf[aisle][level].release(buffer)
    yield env.timeout(put - ctx.now)
    system.landed(tote)
    env.process(_after(env, go, lambda: module.shuttle[aisle][level].release(shuttle)))
    if tote.empty():
        # Back from a station empty. A decant station that found no empty tote to call waited
        # for a filled one to leave before it looked again, and with none to leave it never did.
        module.returning -= 1
        module.feed_all()
        if module.picking_over():
            module.poke_decants()
    t0 = trip.start
    ctx.log.emit(
        ts=t0, type="ASRS_MOVE", actor_id=tote.id, refs=_tote_refs(module, tote),
        from_loc=origin.id, to_loc=STORAGE, dur_ms=trip.end - t0,
        payload={
            **trip.motion(), **_tote_view(module, tote), "trip": kind, "pos": index,
            **({"laps": laps} if laps else {}),
            "sh": {"a": aisle, "l": level, "t": [s0 - t0, on - t0, there - t0, put - t0, put + go - t0], "z": [zf, zf, pz, pz, zf]},
            "lf": {"a": aisle, "k": "in", "t": [l0 - t0, loaded - t0, up - t0, off - t0, off + rise - t0], "y": [ap.CONV_Y, ap.CONV_Y, y, y, ap.CONV_Y]},
        },
    )
    module.stock_back()


# -- decant -----------------------------------------------------------------------------------


def _decant(ctx: SimContext, module: Asrs, dec: Decant):
    """A decant station through the day: take the most exposed SKU's pallet, have a truck
    bring it, and fill empty totes from it until it is gone.

    Once picking is over and no empty tote can come, a pallet called is not brought, and what
    is left of one in work goes back to the reserve position it came from. Waiting on, two
    order books of ten stopped with 336 and 618 units standing at decant and a pallet called
    and never brought, and the day ended without saying so."""
    env = ctx.env
    ahead = module.cfg.decant_ahead_days
    poll = int(config.active().policy.restock.topoff_poll_seconds * 1000)
    while True:
        dec.busy = False
        if not module.decant_jobs:
            if module.posted and dec.operator is not None and not (_on(ctx, dec.operator) and dec.operator.role == "DECANTER"):
                # A day of shifts: nothing to decant, and whoever was moved here, or is off now,
                # leaves the post.
                _release(ctx, module, dec)
            # Decant ahead: an idle station calls the least covered pallet under the ahead cover,
            # and looks again every so often while picking goes on. On a day of shifts, a
            # station someone works.
            # With ``decant_ahead_after_picking`` it goes on once picking is over, until nothing
            # is under the cover: then nothing but a decant job can change that.
            over = module.picking_over()
            if ahead > 0 and (not over or module.cfg.decant_ahead_after_picking) and module.empty_can_come() and (
                not module.posted or dec.operator is not None
            ):
                if _trigger(ctx, module, days=ahead, limit=1, fits=_ahead_fits(ctx, dec)):
                    continue
                dec.wake = env.event()
                yield (dec.wake if over else dec.wake | env.timeout(poll))
                continue
            dec.wake = env.event()
            yield dec.wake
            continue
        if module.posted and dec.operator is None and len(module.decant_jobs) <= sum(
            1 for d in module.decants if d is not dec and d.operator is not None and not d.busy
        ):
            # Stations someone works and that stand idle take the work: no one is called here.
            dec.wake = env.event()
            yield dec.wake
            continue
        if module.posted and dec.operator is not None and any(
            d.busy and d.operator is None and d.staff is not None and not d.staff.triggered for d in module.decants
        ):
            # A pallet in work at another decant station waits for someone: that comes before
            # a new one here.
            _release(ctx, module, dec)
            continue
        # Someone on duty to work it (a day of shifts; without, its own operator always is).
        yield from _man(ctx, module, dec)
        if not module.decant_jobs:
            continue
        job = heapq.heappop(module.decant_jobs)
        dec.busy = True
        order = _lot_order(module, job[5][1]) if len(job) > 4 else None
        for sku_id in ([job[1]] if len(job) == 4 else [lot.sku for lot in job[5][1]]):
            # Its truck's demand is being served.
            module.wanted.pop(sku_id, None)
        if len(job) > 4:
            yield from _decant_receipt(ctx, module, dec, *job[5], order=order)
            continue
        _, sku_id, source, want = job
        sku = ctx.master.skus[sku_id]
        # The trigger committed the pallet; the truck's task commits it again as it takes it.
        ctx.allocate(source, sku_id, -want)
        if not module.empty_can_come():
            # No empty tote is left to fill and no station will empty one: it stays in reserve.
            module.inbound[sku_id] -= want
            continue
        confirm, moved = yield ctx.task(
            "REPLEN", ctx.now, source,
            lambda worker, source=source, sku_id=sku_id, want=want: replen_flow._run(
                ctx, worker=worker, source=source, face_id=dec.pallet_loc, sku=sku_id, want=want,
                wave_id=None, booked=lambda at, qty: None,
            ),
        )
        # What the truck did not bring is no longer on its way.
        module.inbound[sku_id] -= want - max(0, moved)
        if moved <= 0:
            continue
        if confirm > ctx.now:
            yield env.timeout(confirm - ctx.now)
        per_tote = tote_units(sku)
        dec.need += math.ceil(moved / per_tote)
        module.feed(dec)
        opened = last = ctx.now
        setup = _uniform(ctx, module.times.decant_pallet_ms, f"decant-pallet:{sku_id}:{opened}")
        _busy_until(module, dec, ctx.now + setup)
        yield env.timeout(setup)
        yield from _fill(ctx, module, dec, sku_id, moved, opened=opened, setup=setup, last=last, source=source)
        # Totes called for this pallet and not needed after all stay for the next.
        module.stock_back()


def _lot_order(module: Asrs, lots: list) -> list[int] | None:
    """The order a mixed pallet's lots are decanted in, as their indexes, with
    ``decant_wanted_lots_first``: the lots a truck is waiting for first, by their place on
    demand, then the rest as stacked. None (as stacked) without it."""
    if not module.cfg.decant_wanted_lots_first:
        return None
    wanted = module.wanted
    return sorted(range(len(lots)), key=lambda i: (wanted[lots[i].sku][0] if lots[i].sku in wanted else math.inf, i))


def _decant_receipt(ctx: SimContext, module: Asrs, dec: Decant, spot: str, lots: list, order: list[int] | None = None):
    """A mixed pallet of cases from receiving: a putaway truck brings it to the station's
    pallet place, and the station fills totes from it a lot at a time, with one set-up, in
    ``order`` (the lots' indexes; as stacked when None). With no empty tote left to come it
    stays at receiving, and is reported."""
    from flows import restock

    env = ctx.env
    if not module.empty_can_come():
        for lot in lots:
            module.inbound[lot.sku] -= lot.qty
        module.left_at_receiving.extend(lots)
        return
    for lot in lots:
        lot.dest = dec.pallet_loc
    yield ctx.task(
        "PUTAWAY", ctx.now, spot,
        lambda worker: restock.case_tour(ctx, worker=worker, spot=spot, lots=lots, key=f"{lots[0].asn_id}:{lots[0].lpn}"),
    )
    opened = last = ctx.now
    setup = _uniform(ctx, module.times.decant_pallet_ms, f"decant-pallet:{lots[0].sku}:{opened}")
    for i, lot in enumerate(lots if order is None else [lots[k] for k in order]):
        per_tote = tote_units(ctx.master.skus[lot.sku])
        dec.need += math.ceil(lot.qty / per_tote)
        module.feed(dec)
        if i == 0:
            _busy_until(module, dec, ctx.now + setup)
            yield env.timeout(setup)
        last = yield from _fill(
            ctx, module, dec, lot.sku, lot.qty, opened=opened if i == 0 else None, setup=setup if i == 0 else 0,
            last=last, source=None,
        )
    module.stock_back()


def _fill(ctx: SimContext, module: Asrs, dec: Decant, sku_id: str, moved: int, *, opened: int | None, setup: int,
          last: int, source: str | None):
    """Fill the empty totes coming to a decant station from the ``moved`` units of a SKU on its
    pallet. A process step; returns when the station last finished a tote.

    ``opened`` is when the pallet was opened, for the first tote's task, which carries the
    pallet's ``setup``; a later lot of a mixed pallet has none. Once no empty tote can come,
    what is left goes back to ``source`` in reserve, or, for a lot received as cases, stays on
    the pallet and is reported."""
    env, system = ctx.env, module.system
    sku = ctx.master.skus[sku_id]
    per_tote = tote_units(sku)
    cycle = config.active().world.demand.cycle_stock
    draws = opened if opened is not None else last
    left = moved
    n = 0
    while left > 0:
        waited_from = ctx.now
        while True:
            if module.posted and dec.operator is not None and not dec.at_work and dec.pipeline == 0 and not ctx.shifts.on_shift(dec.operator.id, ctx.now):
                # Whoever finished what was in hand past their shift's end goes home; the pallet
                # stays for the next person, if anyone can come today. Checked at every wake: a
                # tote on its way to someone past their shift's end is turned back (`wanting`).
                _release(ctx, module, dec)
                module.feed(dec)
            if dec.at_work or not (dec.pipeline > 0 or (module.empty_can_come() and _feeds(ctx, module, dec))):
                break
            dec.wake = env.event()
            yield dec.wake
        waited = ctx.now - waited_from
        if not dec.at_work:
            if source is not None:
                yield from _hand_back(ctx, module, dec, sku_id, source, left)
            else:
                dec.need = 0
            break
        if module.posted:
            # A break, the end of a shift, a station that wants its operator back: whoever is
            # here goes between totes, and the tote waits for the next person.
            yield from _man(ctx, module, dec)
            if opened is not None and dec.since > opened:
                # Posted here since the pallet was opened: the set-up was before they came, and
                # their first tote starts as they do.
                opened, setup = None, 0
        tote, head, place = dec.at_work.pop(0)
        fill = min(left, per_tote)
        # The first tote's task carries the pallet's set-up; every task runs from the end
        # of the one before, so a wait for an empty tote shows as a wait.
        start = opened if n == 0 and opened is not None else ctx.now
        if per_tote >= sku.units_per_case:
            cases = math.ceil(fill / sku.units_per_case)
            ms = sum(
                _uniform(ctx, module.times.decant_case_ms, f"decant-case:{sku_id}:{draws}:{n}:{c}") for c in range(cases)
            )
        else:
            # A case no tote can take is opened for the first tote it fills and finished
            # into the next: the cases opened for this tote, and its share of a case's time.
            done = moved - left
            cases = math.ceil((done + fill) / sku.units_per_case) - math.ceil(done / sku.units_per_case)
            ms = int(round(
                _uniform(ctx, module.times.decant_case_ms, f"decant-case:{sku_id}:{draws}:{n}:0") * fill / sku.units_per_case
            ))
        handle = ms + (setup if n == 0 else 0)
        _busy_until(module, dec, ctx.now + ms)
        yield env.timeout(ms)
        now = ctx.now
        left -= fill
        ctx.take(dec.pallet_loc, sku_id, fill, now)
        ctx.put(STORAGE, sku_id, fill, now)
        module.inbound[sku_id] -= fill
        system.refill(tote, sku_id, fill, per_tote)
        filled = ctx.log.emit(
            ts=now, type="ASRS_DECANT", actor_id=dec.operator.id, refs={"sku": sku_id, "lpn": tote.id},
            from_loc=dec.pallet_loc, to_loc=STORAGE,
            payload={
                "qty": fill, "cases": cases, "tote": tote.id, "station": dec.id,
                "left": left, "of": moved, "handleMs": handle,
                # On a day of cycle stock, how long the station stood for this empty tote.
                **({"waitMs": waited} if cycle else {}),
                **_tote_view(module, tote),
            },
        )
        walked = _walked(dec)
        ctx.log.ledger(
            id=f"DCN-{ctx.next_id('DCN'):06d}", type="DECANT", status="DONE", operator_id=dec.operator.id,
            sku=sku_id, qty=fill, lpn=tote.id, from_loc=dec.pallet_loc, to_loc=STORAGE,
            zone=ctx.zone_of(dec.id), assigned_ts=min(last, start - walked), start_ts=start - walked, end_ts=now,
            travel_ms=walked, handle_ms=handle, event_ids=[filled["id"]],
        )
        dec.operator.free_at = last = now
        n += 1
        env.process(_put_away(ctx, module, tote, dec, head, place, "store"))
    return last


def _hand_back(ctx: SimContext, module: Asrs, dec: Decant, sku_id: str, source: str, left: int):
    """What is left of a decant station's pallet back to the reserve position it came from, by
    truck: picking is over, and no empty tote can come to fill."""
    dec.need = 0
    _, moved = yield ctx.task(
        "REPLEN", ctx.now, dec.pallet_loc,
        lambda worker: replen_flow._run(
            ctx, worker=worker, source=dec.pallet_loc, face_id=source, sku=sku_id, want=left,
            wave_id=None, booked=lambda at, qty: None,
        ),
    )
    module.inbound[sku_id] -= max(0, moved)
