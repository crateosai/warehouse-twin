"""Simulation context — the shared state every flow module operates on.

One ground truth, projected four ways. There is a single inventory ledger, a
single resource roster and a single event log; WMS, OMS, TMS and YMS are filters over
them, never independent generators. That is why the systems cannot contradict each other:
there is nothing to reconcile.

The context also owns the two invariants that are cheapest to enforce at the point of
writing rather than to detect afterwards:

* **Conservation** — ``take()`` refuses to draw more than a location holds, so inventory
  cannot go negative by construction.
* **Continuity** — every actor's moves chain (each move starts where the last ended),
  because motion is always emitted from ``Worker.at``. This is what makes the app's
  no-teleport property test meaningful rather than tautological.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import inspect
import math
import zlib

import numpy as np
import simpy

import config
from demand import MasterData
from events import EventLog
import facility as fac_mod
from facility import Facility
from disruptions import Disruptions
import shifts as shifts_mod
from routing import NavGraph, keep_right, park_alongside, polyline_3d, round_corners, simplify, travel_ms
from traffic import Footprint, Traffic

def speed_of(equipment: str | None) -> float:
    """Metres per second by equipment class. Walking is the default for unaided roles.

    A rider order picker is a vehicle, not a pedestrian — walking speed made every
    each-pick tour read as gliding.
    """
    ph = config.active().policy.physics
    return {
        None: ph.walk_speed,
        "ORDER_PICKER": ph.order_picker_speed,
        "PALLET_JACK": ph.forklift_speed,
        "FORKLIFT": ph.forklift_speed,
        "REACH_TRUCK": ph.forklift_speed,
        "DOUBLE_FORKLIFT": ph.forklift_speed,
        "AMR": ph.amr_speed,
        "PICK_CART": ph.cart_speed,
    }.get(equipment, ph.walk_speed)


#: Corner radius for materials-handling equipment. A counterbalance truck turns in about
#: 1.8 m; a rider pallet truck rather less. Small enough that a spur onto a pick face is
#: barely affected, large enough that an aisle head is a sweep rather than a pivot.
MHE_CORNER_R = 1.4

#: A collaborative robot turns on its own axis, so it takes corners tight and pulls in to a
#: face nose-first off the face's short spur, never leaving its lane before it.
#: Pulling alongside, as a side-picker does, drifted the robot out of its lane over the last
#: metres and through the person already waiting at the face's pick stand: 75 robot-person
#: samples in the aisles of a 200-order day, traced to that approach.
AMR_CORNER_R = 0.3

#: Machines that pick from the side, and the faces they pull alongside (`park_alongside`).
#: A reach truck or forklift at a face is putting a pallet into it, and faces it.
ALONGSIDE_EQUIPMENT = frozenset({"ORDER_PICKER", "PALLET_JACK", "PICK_CART"})

#: A person turns a pick cart about its own length (the cart building).
CART_CORNER_R = 0.6
#: Where two carts work a bay, a cart pulls in beside the shelving and out again as a person
#: pushes it: across from its lane over this much of the aisle, and straight for the last of
#: it. An order picker's 4 m and 1.5 m (`routing.PARK_LEAD_M`) carried a cart leaving a bay
#: along the face line into the next bay's second stand, 1.8 m ahead: on book 42 with 26 carts,
#: 29 cart moves found no planned route, against 15.
CART_ALONGSIDE_LEAD_M = 1.5
CART_ALONGSIDE_TAIL_M = 0.3
PICK_FACE_TYPES = frozenset({"EACH_PICK", "CASE_PICK"})
#: Where a side-picker pulls alongside: a pick face, or a bay's second cart stand, which is on
#: the same face line (the cart building, two carts a bay).
ALONGSIDE_STOPS = PICK_FACE_TYPES | {"CART_STAND"}


class InventoryError(RuntimeError):
    """Raised when the model would draw stock that does not exist."""


@dataclass
class Worker:
    """A resource with a position and a next-free time."""

    id: str
    role: str
    equipment: str | None
    max_level: int
    at: str
    free_at: int
    #: Fired by the pool with the task a waiting unit has been bound to.
    wake: "simpy.Event | None" = field(default=None, repr=False, compare=False)
    #: The band of walkways a zone picker keeps to; None takes work anywhere.
    zone: int | None = None

    @property
    def speed(self) -> float:
        return speed_of(self.equipment)


@dataclass
class Move:
    """A computed traversal: the baked polyline plus the time it takes."""

    path: list[list[float]]
    dur_ms: int
    metres: float
    #: Milliseconds from the move's start at each path vertex, when traffic planning made it
    #: wait somewhere; None when it drives the path at one speed.
    timeline: list[int] | None = None
    #: Who stood in the way, when the move was only probed (`SimContext.go`); None once planned.
    blocked: list[str] | None = None
    #: When the move began, waits for the way to clear included (`SimContext.go`).
    start: int | None = None

    @property
    def motion(self) -> dict:
        """The payload keys a motion event carries for this move."""
        if self.timeline is None:
            return {"path": self.path}
        return {"path": self.path, "timeline": self.timeline}


#: How long a mover waits for a unit at work to move off its way before driving unplanned,
#: and how often it looks again meanwhile (`SimContext.go`).
GO_WAIT_MS = 10 * 60_000
GO_RECHECK_MS = 30_000
GO_DETOUR_AFTER_MS = 60_000
#: How long a stand point is held for a unit waiting to leave it, renewed each time it looks
#: again. Past GO_WAIT_MS the unit drives anyway (`go`), so it cannot need longer. It was
#: for ever (2**62): a hold never released left the face booked at 2**62, and a
#: replenishment waiting for it re-checked every 30 s of simulated time without end.
FACE_HOLD_MS = GO_WAIT_MS + GO_RECHECK_MS

#: A powered unit's footprint, metres: what the traffic planner reserves as it drives and
#: stands. Mirrors `scripts/fidelity/shapes.mjs`, which checks the same rectangles.
FOOTPRINT_OF: dict[str, Footprint] = {
    "ORDER_PICKER": Footprint(2.4, 1.15),
    "FORKLIFT": Footprint(2.4, 1.15),
    "PALLET_JACK": Footprint(2.4, 1.15),
    "REACH_TRUCK": Footprint(2.4, 1.15),
    "DOUBLE_FORKLIFT": Footprint(2.6, 1.2),
    # A collaborative robot with its tray, whose rim overhangs the drive body.
    "AMR": Footprint(0.70, 0.68),
    # A pick cart and the person pushing it (the cart building): a shelf cart for
    # eight shipping cartons, two to a shelf, about 0.9 m long, and its picker behind it.
    "PICK_CART": Footprint(1.2, 0.6),
}

#: People who work among robots are traffic-planned like powered units, because
#: that is how the floor works: robots and people avoid each other. Unplanned, a zone picker
#: called to a robot's next stop walked out with it in the same keep-right lane, a little
#: faster, and through it. Only these roles, which exist only on robot runs, so every other
#: person and every conventional day are planned exactly as before.
PERSON_FOOTPRINT = Footprint(0.6, 0.6)
PLANNED_ROLES = frozenset({"ZONE_PICKER", "INDUCTOR", "PALLETIZER"})


def check_can_close(env: simpy.Environment, tasks: list) -> None:
    """Stop a day that can no longer close, from the process that would otherwise poll for good.

    A dispatcher looks for staged freight every minute until the day closes, and the day closes
    once every task has finished (`generate.run_simulation`). With nothing else scheduled, a
    task still waiting waits for something that will never happen, such as a person who has
    gone home. The generator would run without end and write nothing, so it stops here and
    names what is waiting.
    """
    if env.peek() != float("inf"):
        return
    waiting = [getattr(p, "name", type(p).__name__) for p in tasks if not p.triggered]
    names = ", ".join(sorted(set(waiting)))
    raise RuntimeError(
        "the day cannot close: nothing more is scheduled"
        + (f" and {len(waiting)} task(s) still wait ({names})" if waiting else "")
    )


def leaves_floor(worker: "Worker") -> bool:
    """Whether this person is off the floor when they are not at work, on a day of shifts.

    The people at a post are (`AMR_POSTS`): a zone associate, an inductor or a palletizer on a
    break, gone home or not yet in holds no ground, so nobody called to where they last stood
    waits for them to move (`SimContext.move`). The bundle has no event for leaving the floor,
    so the app draws them where they last stood.

    It is so in every building. A cart or a shuttle building's palletizer used to hold the lane
    end they stood at through a break and after their shift, and the palletizer called there
    waited ``GO_WAIT_MS`` for them every time: ten minutes a visit to one lane, behind someone
    who had gone home.
    """
    return worker.equipment is None and worker.role in AMR_POSTS


#: The keep-right offset for robot-zone units. The building's lane (`routing.LANE_OFFSET`) is
#: sized for 2.4 m lift trucks; drawn and planned 0.85 m off a face's short spur, a robot or a
#: person swept the ground of the next stand along the aisle, where someone stood until their
#: next move, and both sides found no route: 301 unplanned moves in a 200-order day. At 0.5 m a
#: robot and a person still pass in a 4.1 m aisle, and each spur's sweep clears its neighbours.
ROBOT_ZONE_LANE_M = 0.5


def lane_for(worker: "Worker | None") -> float | None:
    """The robot-zone lane for robots and the people planned among them; None for the default."""
    if worker is None:
        return None
    if worker.equipment == "AMR" or (worker.equipment is None and worker.role in PLANNED_ROLES):
        return ROBOT_ZONE_LANE_M
    if worker.equipment == "PICK_CART":
        # A cart is as narrow as a robot and works the same aisles: two pass in a pick aisle
        # in these lanes, and one passes a cart parked at a bay.
        return ROBOT_ZONE_LANE_M
    return None


def footprint_of(worker: "Worker | None") -> Footprint | None:
    """What the traffic planner reserves for this unit as it moves and stands, if anything."""
    if worker is None:
        return None
    if worker.equipment:
        return FOOTPRINT_OF.get(worker.equipment)
    return PERSON_FOOTPRINT if worker.role in PLANNED_ROLES else None


@dataclass(eq=False)
class Request:
    """A task waiting in its role's queue for a unit."""

    role: str
    near: str
    equipment: str | None
    since: int
    seq: int
    bound: simpy.Event
    done: simpy.Event
    #: Only a unit keeping to this band may take it; None, any unit of the role. On
    #: a day of shifts, a post shared out among the people on shift (`shifts.LanePost`).
    zone: "int | shifts_mod.LanePost | None" = None


class Pool:
    """Resource assignment: the earliest-available worker of the right kind, nearest first.

    Late binding: a task queues on its role, and an idle unit takes it at once
    or the next one to free does, whichever is nearest by travel. A unit's ``free_at`` is
    never a promise about the future; it is when the task it is doing now ends. Booking a
    unit ahead for a start in the future — ``acquire``, which every flow used before —
    is gone.
    """

    def __init__(
        self, workers: dict[str, Worker], graph: NavGraph, disruptions: "Disruptions | None" = None
    ) -> None:
        self._workers = workers
        self._graph = graph
        #: An empty set answers "available" to everything, so the pool behaves exactly as
        #: it did before disruptions existed without a single branch for the empty case.
        self.disruptions = disruptions if disruptions is not None else Disruptions()
        self._by_role: dict[str, list[Worker]] = {}
        for worker in workers.values():
            self._by_role.setdefault(worker.role, []).append(worker)
        for group in self._by_role.values():
            group.sort(key=lambda w: w.id)
        self._idle: list[Worker] = []
        self._queue: list[Request] = []
        self._seq = 0
        self._dist: dict[tuple[str, str], float] = {}
        #: The day's shifts (`shifts.py`), on a day that moves idle people to other work; None,
        #: a task is only ever its own role's.
        self.shifts = None

    def worker(self, worker_id: str) -> Worker:
        return self._workers[worker_id]

    def ids(self) -> list[str]:
        return list(self._workers)

    def of_role(self, role: str) -> list[Worker]:
        return self._by_role.get(role, [])

    # -- late binding ------------------------------------------------------------

    def _travel_ms(self, w: Worker, near: str) -> float:
        key = (w.at, near)
        if key not in self._dist:
            self._dist[key] = self._graph.route_length(w.at, near)
        return self._dist[key] / w.speed * 1000

    def _lower_ms(self, w: Worker, near: str) -> float:
        """Straight-line travel: a lower bound on the route, since edges are straight."""
        return math.dist(self._graph.node_of(w.at), self._graph.node_of(near)) / w.speed * 1000

    def _best(self, items, bound, exact):
        """The item minimising ``exact``, routing only those whose ``bound`` could beat it.

        ``bound(i) <= exact(i)[0]`` for every item. Scoring every queued task by a full
        route made the pool most of the generation time.
        """
        best, best_key = None, None
        for item in sorted(items, key=bound):
            if best_key is not None and bound(item)[0] > best_key[0]:
                break
            key = exact(item)
            if best_key is None or key < best_key:
                best, best_key = item, key
        return best

    def _best_task(self, w: Worker, reqs: list[Request]) -> Request:
        # Its own role's work first; another role's only with none of its own waiting.
        own = [r for r in reqs if r.role == w.role]

        def weight(r: Request) -> int:
            # A post can count the walk to its tasks for more than its length (`LanePost`).
            return r.zone.walk_weight if isinstance(r.zone, shifts_mod.LanePost) else 1

        return self._best(
            own or reqs,
            lambda r: (r.since + weight(r) * self._lower_ms(w, r.near), r.seq),
            lambda r: (r.since + weight(r) * self._travel_ms(w, r.near), r.seq),
        )

    def _fits(self, w: Worker, req: Request, now: int) -> bool:
        if w.role == req.role:
            # Its own equipment, held or left where it takes it back (`shifts.kit`).
            kit = w.equipment if self.shifts is None else self.shifts.home.get(w.id, w.equipment)
            if req.equipment is not None and kit != req.equipment:
                return False
            if isinstance(req.zone, shifts_mod.LanePost):
                # Posts shared out among the people on shift now (`Shifts.fits_post`).
                return self.shifts.fits_post(w, req.zone, now)
            return req.zone is None or w.zone == req.zone
        # Moved to other work (`shifts.py`): any of the role's tasks, with the equipment that
        # work takes, whatever band its own people keep to.
        if self.shifts is None or not shifts_mod.may_take(self.shifts, w, req.role):
            return False
        return req.equipment is None or shifts_mod.KIT.get((w.role, req.role)) == req.equipment

    def _helps(self, w: Worker, req: Request, now: int) -> bool:
        """Whether an idle unit with no task of its own waiting may take this one from a post
        next to its own: a zone associate, from a neighbouring cell (`Shifts.helps_post`)."""
        return (
            self.shifts is not None and w.role == req.role and isinstance(req.zone, shifts_mod.LanePost)
            and self.shifts.helps_post(w, req.zone, now)
        )

    def _stands(self, w: Worker, req: Request) -> bool:
        """Whether the unit already stands where a cell's task is: one of the role's people, at
        the stand the robot has come to. Free, they pick for it whoever keeps the cell. Called
        from elsewhere, the cell's own associate waited for that stand to clear, and nothing
        asks a person standing free to step off it."""
        return (
            self.shifts is not None and w.role == req.role and w.at == req.near
            and isinstance(req.zone, shifts_mod.LanePost) and req.zone.place is not None
        )

    def _bind(self, w: Worker, req: Request) -> None:
        shifts_mod.promise(self.shifts, w, req.role)
        req.bound.succeed(w)
        if w.wake is not None and not w.wake.triggered:
            w.wake.succeed(req)

    def withdraw(self, req: Request) -> bool:
        """Take back a task no unit has taken yet, as a trailer that cannot wait any longer for
        a loader does. Returns whether it was still waiting; a bound task is the unit's."""
        if req.bound.triggered or req not in self._queue:
            return False
        self._queue.remove(req)
        return True

    def request(
        self, env: simpy.Environment, role: str, near: str, *, equipment: str | None = None, zone: "int | shifts_mod.LanePost | None" = None
    ) -> Request:
        """Queue a task on its role; ``bound`` fires with the unit that takes it.

        An idle unit takes it now, nearest first. With none, it waits for the next unit of
        its kind to free — and a unit out of service while idle is woken when it is back.
        """
        now = int(env.now)
        self._seq += 1
        req = Request(role, near, equipment, now, self._seq, env.event(), env.event(), zone)
        idle = [w for w in self._idle if self._fits(w, req, now)]

        def free(w: Worker) -> bool:
            return self.disruptions.worker_available(w.id, w.role, w.equipment, now)

        ready = [w for w in idle if free(w)]
        here = [w for w in self._idle if self._stands(w, req) and free(w)]
        if here:
            # Someone stands free at the bay the robot has come to: they pick for it.
            ready = [w for w in here if w in ready] or here
        elif not ready:
            # No one whose task it is stands free: a neighbour who does, if the post has one.
            ready = [w for w in self._idle if self._helps(w, req, now) and free(w)]
        if ready:
            # The role's own people first; someone moved from other work only when none is free.
            own = [w for w in ready if w.role == role]
            w = self._best(
                own or ready,
                lambda w: (self._lower_ms(w, near), w.id),
                lambda w: (self._travel_ms(w, near), w.id),
            )
            self._idle.remove(w)
            self._bind(w, req)
            return req
        if not any(self._fits(w, req, now) for w in self._by_role.get(role, [])):
            raise RuntimeError(f"no resource available for role={role} equipment={equipment} zone={zone}")
        self._queue.append(req)
        # Offered again to each idle unit away now as it is back: those whose task it is, then
        # the neighbours who may step in for it.
        for w in idle + [w for w in self._idle if w not in idle and self._helps(w, req, now)]:
            back = self.disruptions.available_from(w.id, w.role, w.equipment, now)
            if back >= shifts_mod.FOREVER:
                continue  # gone home for the day
            env.timeout(back - now).callbacks.append(lambda _, w=w: self._reoffer(env, w))
        return req

    def idle(self, env: simpy.Environment, w: Worker) -> Request | None:
        """A unit is free: it takes the best queued task, or waits in the idle list.

        Best is the earliest the task could start if this unit took it — queued since plus
        the travel to it — so the nearest task wins among equals and none starves. A post can
        count the travel for more, so the nearest goes first (`LanePost.walk_weight`).
        """
        req = self._waiting_for(w, int(env.now))
        if req is not None:
            self._queue.remove(req)
            shifts_mod.promise(self.shifts, w, req.role)
            req.bound.succeed(w)
            return req
        w.wake = env.event()
        self._idle.append(w)
        return None

    def leave_idle(self, w: Worker) -> None:
        self._idle.remove(w)

    def is_idle(self, w: Worker) -> bool:
        return w in self._idle

    def _waiting_for(self, w: Worker, now: int, own: bool = True, helps: bool = True) -> Request | None:
        """The queued task a free unit takes: with ``own``, the best of its own, with one at
        the stand it is on (`_stands`); with none of those and ``helps``, the best waiting at
        the post next to its own (`_helps`). None when nothing waits for it."""
        fits = [r for r in self._queue if self._fits(w, r, now) or self._stands(w, r)] if own else []
        if not fits and helps:
            fits = [r for r in self._queue if self._helps(w, r, now)]
        return self._best_task(w, fits) if fits else None

    def reoffer_all(self, env: simpy.Environment) -> None:
        """Offer the queue again to every idle unit: on a day of shifts, as posts are shared out
        again at a shift's start or end, or as someone goes on a break with work waiting. Each
        unit is offered its own tasks, and then a neighbour what is left waiting next to them."""
        for w in list(self._idle):
            self._reoffer(env, w, helps=False)
        for w in list(self._idle):
            self._reoffer(env, w, own=False)

    def _reoffer(self, env: simpy.Environment, w: Worker, own: bool = True, helps: bool = True) -> None:
        if w not in self._idle:
            return
        now = int(env.now)
        if not self.disruptions.worker_available(w.id, w.role, w.equipment, now):
            return
        req = self._waiting_for(w, now, own, helps)
        if req is not None:
            self._queue.remove(req)
            self._idle.remove(w)
            self._bind(w, req)


@dataclass
class SimContext:
    """Everything a flow module needs, and the only place mutable state lives."""

    fac: Facility
    master: MasterData
    log: EventLog
    rng: np.random.Generator
    pool: Pool
    #: Opening balances at the window start.
    inv: dict[str, int]
    #: The run seed, from which each task's own random stream is derived (`draw`).
    seed: int = 0
    #: Timestamped changes against those balances, keyed ``locId|sku``.
    deltas: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    #: Stock committed to released work not yet picked, keyed ``locId|sku`` (``allocate``).
    allocated: dict[str, int] = field(default_factory=dict)
    #: What is going wrong today, resolved against the clock. Defaults to an empty set
    #: rather than to None: "nothing is wrong" is a real answer, and making it an object
    #: means no caller has to branch on whether disruptions exist before asking.
    disruptions: "Disruptions" = field(default_factory=lambda: Disruptions())
    #: Home service stand per jack, assigned on first use — exclusive by construction,
    #: like charge bays. Sharing the nearest stand just moved the pile-up out of the
    #: lanes and onto the stand.
    stand_of: dict[str, str] = field(default_factory=dict)
    #: When each rack bay's stand point next frees, keyed by bay (location id without its
    #: level suffix), so a picker at the floor face and a reach truck at the reserve above
    #: it contend for the same spot — which they physically do.
    _face_free: dict[str, int] = field(default_factory=dict)
    #: Stand points held by a unit that finished there and is waiting for its way out to
    #: clear (`go`), keyed by bay: (who, when the point was free before it began waiting).
    _held_face: dict[str, tuple[str, int]] = field(default_factory=dict)
    #: Space-time reservations for powered units. When set, a move that names
    #: its vehicle and its start time is planned around every move planned before it.
    planner: Traffic | None = None
    #: Asks an idle unit to clear the way — drive off now — returning whether it did
    #:. The equipment flow provides it; without it nothing is cleared.
    clear: Callable[[str], bool] | None = None
    _clearing: bool = False
    _probing: bool = False
    _patient_out: bool = False
    _left: dict = field(default_factory=dict)
    #: Assigned charge position per powered unit, filled in by the equipment flow. Empty
    #: when that flow is not wired, which is what makes it removable.
    charge_bays: dict[str, str] = field(default_factory=dict)
    #: The one clock. Every flow becomes a process on it, phase by phase; until
    #: then the job loop is the only process and the flows still plan their own futures.
    env: simpy.Environment | None = None
    #: Untimed routes by (from, to, speed, corner radius): a leg is planned twice, once for
    #: its duration and once at departure (``approach``), and the geometry never changes.
    _routes: dict[tuple, tuple] = field(default_factory=dict)
    #: Every task process started with ``task``, so the day can wait for them to finish.
    tasks: list[simpy.Process] = field(default_factory=list)
    #: Called with (owner, at) whenever a planned move takes a unit off where it stood, whichever
    #: flow moved it. The AMR flow frees a robot's stopping point here. None without.
    on_leave_point: Callable[[str, int], None] | None = None
    #: Points a unit stands on waiting to leave, by unit, as its flow declared (`hold_point`).
    _waiting_on: dict[str, str] = field(default_factory=dict)
    #: A day with store routes: what the building knows of each scheduled truck as the day
    #: goes (`flows/trucks.py`). None on any other day.
    trucks: object | None = None
    #: A day released by truck: the release plan, which the picking flows tell when their
    #: released work runs out (`flows/release.py`). None on any other day.
    release: object | None = None
    #: A day whose pick faces are replenished in layers: the replenishment controller, which
    #: the picking flows tell when a face's stock is committed (`flows/restock.py`). None on
    #: any other day.
    restock: object | None = None
    #: Called with a unit that has freed with nothing queued for it, before it waits
    #: (`flows/equipment.py::unit`). None on a day that gives idle units no work of its own.
    on_idle: Callable[["Worker"], None] | None = None
    #: The day's shifts (`shifts.py`): who is on when, and who may move to other work. None on a
    #: day without shifts, where everyone is on from the window's open.
    shifts: object | None = None

    @property
    def now(self) -> int:
        """Simulation time, epoch milliseconds."""
        assert self.env is not None, "no simulation clock: run_simulation creates it"
        return int(self.env.now)

    # -- face occupancy ------------------------------------------------------------------

    @staticmethod
    def _bay_key(loc_id: str) -> str:
        head, sep, tail = loc_id.rpartition("-L")
        if sep and tail.isdigit():
            return head
        # A shelf slot in a robot pick module: every slot in a bay is picked from
        # the one place in the aisle, so the bay is what two units must not share.
        head, sep, tail = loc_id.rpartition("-S")
        return head if sep and tail.isdigit() else loc_id

    def is_robot_bay(self, loc_id: str) -> bool:
        """A pick bay robots stop at: a slot of the robot pick module, on a run with robots.
        Or one cart pickers stop at, on a cart-picking run (the cart building): a
        truck replenishing it keeps to the middle of the aisle and leaves when it is done,
        for the same reason."""
        roster = config.active().policy.roster
        if roster.robots <= 0 and roster.cart_pickers <= 0:
            return False
        loc = self.fac.locations.get(loc_id)
        return loc is not None and loc.type == "EACH_PICK" and fac_mod.in_amr_module(loc.aisle)

    def face_peek(self, loc_id: str, start: int) -> int:
        """When work at this face could begin, without reserving it.

        Exists so a flow can discover the *actual* start of its next task — after queue
        and replenishment waits — and decide to send the machine to charge first. The
        park decision used to be made at plan time, before those shifts were known, so a
        truck could stand idle at a face for a quarter-hour that the planner never saw.
        """
        return max(start, self._face_free.get(self._bay_key(loc_id), 0))

    def face_slot(self, loc_id: str, start: int, hold_ms: int, gap_ms: int = 1500) -> int:
        """Reserve the stand point at this face; returns when work can actually begin.

        One person fits in front of a slot. Without this, two tours picking the same face
        at overlapping times put two machines on the identical stand point at distance
        zero — the single largest collision pair the harness found, 118 samples of two
        case pickers standing inside each other, both idle. Queueing is the honest fix:
        the second arrival waits, exactly as a person would.
        """
        key = self._bay_key(loc_id)
        begin = max(start, self._face_free.get(key, 0))
        self._face_free[key] = begin + hold_ms + gap_ms
        return begin

    def _count(self, reason: str) -> None:
        table = self.planner.table
        table.unplanned[reason] = table.unplanned.get(reason, 0) + 1

    def left(self, owner: str) -> simpy.Event:
        """An event that fires when this vehicle next moves off where it stands."""
        event = self._left.get(owner)
        if event is None or event.triggered:
            event = self._left[owner] = self.env.event()
        return event

    def _on_leave(self, owner: str) -> None:
        event = self._left.pop(owner, None)
        if event is not None and not event.triggered:
            event.succeed()

    def go(self, leg: Callable[[int | None], "Move"]):
        """A process step: plan the move now, or wait where the unit stands until it can be.

        A unit at work on the way holds its ground until it next moves, and when that will
        be is not known until it does. So the mover waits for it to move off — checking
        again every ``GO_RECHECK_MS`` in case the way clears otherwise — for up to
        ``GO_WAIT_MS``, and then drives unplanned, counted. The wait is part of the move: it
        is drawn as the vehicle standing at its start,
        and ``Move.start`` is when the move, wait included, began.
        """
        began = self.now
        while True:
            self._probing = True
            # After a minute behind a unit at work, a way round is worth searching for.
            self._patient_out = self.now - began >= GO_DETOUR_AFTER_MS
            try:
                move = leg(self.now)
            finally:
                self._probing = False
                self._patient_out = False
            if move.blocked is None:
                break
            if not move.blocked or self.now - began >= GO_WAIT_MS:
                move = leg(self.now)
                break
            yield self.env.any_of([self.left(o) for o in move.blocked] + [self.env.timeout(GO_RECHECK_MS)])
        waited = self.now - began
        if waited:
            timeline = move.timeline or [0, move.dur_ms]
            path = move.path
            if move.timeline is None:
                # Uniform over the path, as drawn without a timeline.
                arc = [0.0]
                for p, q in zip(path, path[1:]):
                    arc.append(arc[-1] + ((q[0] - p[0]) ** 2 + (q[2] - p[2]) ** 2) ** 0.5)
                total = arc[-1] or 1.0
                timeline = [int(move.dur_ms * m / total) for m in arc]
                timeline[-1] = move.dur_ms
            move = Move(
                path=[path[0]] + path,
                dur_ms=move.dur_ms + waited,
                metres=move.metres,
                timeline=[0] + [waited + t for t in timeline],
            )
        move.start = began
        return move

    def wait_way(self, from_loc: str, to_loc: str, worker: "Worker"):
        """A process step: wait where the unit stands until the way from `from_loc` is clear.

        For a unit about to go somewhere it must not wait — a build stand, to lift a pallet
        and leave — so that it waits here instead. Clear means no unit at work
        on the way and none standing where it stops, the same test `move` makes; nothing is
        planned or reserved, and after GO_WAIT_MS it goes anyway, as `go` does.
        """
        fp = footprint_of(worker)
        if self.planner is None or fp is None:
            return
        began = self.now
        path = [(p[0], p[2]) for p in self.move(from_loc, to_loc, worker.speed, who=worker).path]
        while self.now - began < GO_WAIT_MS:
            standing = self.planner.standing_on(worker.id, fp, path)
            at_goal = self.planner.standing_on(worker.id, fp, path[-2:])
            blockers = [o for o in standing if self.pool.worker(o).free_at > self.now or o in at_goal]
            if not blockers:
                return
            yield self.env.any_of([self.left(o) for o in blockers] + [self.env.timeout(GO_RECHECK_MS)])

    def approach(
        self,
        loc_id: str,
        hold_ms: int,
        leg: Callable[[int | None], "Move"],
        ready: "simpy.Event | None" = None,
    ):
        """Wait where the unit stands, then leave so it arrives when the face is free.

        A process step (``yield from``). ``leg(at)`` plans the move; it is planned twice,
        once untimed for its duration and once at the real departure, so the move is
        decided at the instant it starts against everything booked by then. ``ready``, when
        given, is an event whose value is when the face has stock.

        Returns ``(move, work_at, starve_ms, queue_ms)``: the move, when work at the face
        begins, and the wait split into no stock (starvation) and a unit ahead (queue).
        """
        env = self.env
        leg_ms = leg(None).dur_ms
        called = self.now
        first = called + leg_ms
        if ready is not None and not ready.triggered:
            yield ready
        ready_at = int(ready.value) if ready is not None else 0
        # Stock is there when it lands, but a unit waiting to learn when that is cannot
        # leave before it knows: both are starvation, not a unit ahead at the face.
        stocked = max(ready_at, self.now + leg_ms) if ready is not None else first
        while True:
            target = self.face_peek(loc_id, max(self.now + leg_ms, ready_at))
            if target <= self.now + leg_ms:
                break
            # Looked at again at least every GO_RECHECK_MS: a point held by a unit waiting to
            # leave it frees when that unit goes, which no one knows in advance.
            yield env.timeout(min(target - leg_ms - self.now, GO_RECHECK_MS))
        # Planned at the real departure. A move stretched by traffic is travel, not queue
        #: the queue is only the wait to leave that was not for stock, plus any
        # wait at the face after arriving.
        # Traffic waits happen inside `go` and are part of the move, so they count as its
        # travel; the queue is the wait to leave that was not for stock, plus any wait at
        # the face after arriving.
        depart = self.now
        move = yield from self.go(leg)
        work = self.face_slot(loc_id, move.start + move.dur_ms, hold_ms)
        starve = max(0, stocked - first)
        queue = max(0, depart - called - starve) + (work - move.start - move.dur_ms)
        return move, work, starve, queue

    def hold_point(self, loc_id: str, owner: str) -> None:
        """Keep the point a unit stands on while it waits there to leave (`_hold_face`).

        Unlike a hold the planner takes while a unit is blocked, a release does not free it:
        only the unit leaving does (`face_release`).
        """
        self._hold_face(loc_id, owner)
        self._waiting_on[self._bay_key(loc_id)] = owner

    def _hold_face(self, loc_id: str, owner: str) -> None:
        """A unit waiting to leave a stand point still stands on it.

        The point's reservation ended with the unit's task, so the next unit was sent to it
        while the first stood there waiting for its way out to clear: two pickers on one pick
        face, the largest both-standing pair left in storage. Held until the unit leaves, and
        never longer than FACE_HOLD_MS past the last time it looked.
        """
        key = self._bay_key(loc_id)
        held = self._held_face.get(key)
        if held is not None and held[0] != owner:
            if self._face_free.get(key, 0) > self.now:
                return
            # Another unit's hold that ran out without it leaving: counted, so a leak shows.
            self._count("face hold lapsed")
            held = None
        if held is None:
            self._held_face[key] = (owner, self._face_free.get(key, 0))
        self._face_free[key] = max(self._face_free.get(key, 0), self.now + FACE_HOLD_MS)

    def _leave_face(self, owner: str, at: int) -> None:
        """The unit is moving: whatever stand point it held, it has left.

        By owner, not by where the move starts. A unit stands in one place, and the move that
        takes it off a held point does not always start there — one cleared off to its bay
        leaves from wherever its record says it is — so a hold keyed on the start was left
        behind, to lapse.
        """
        if self.on_leave_point is not None:
            self.on_leave_point(owner, at)
        for key in [k for k, who in self._waiting_on.items() if who == owner]:
            del self._waiting_on[key]
        for key, held in list(self._held_face.items()):
            if held[0] == owner:
                del self._held_face[key]
                self._face_free[key] = max(held[1], at)

    def face_release(self, loc_id: str, at: int) -> None:
        """A unit holding this stand point until it left has left: free it from ``at``.

        Not while a unit its flow declared waiting there still stands on it (`hold_point`):
        only its leaving frees that (`_leave_face`). A robot bound to a job gave up its stand
        here at once, a moment after its mission had held the stand for the wait for an
        induct, and a second robot was sent onto it.
        """
        key = self._bay_key(loc_id)
        if key in self._waiting_on:
            return
        if self._face_free.get(key, 0) > at:
            self._face_free[key] = at

    def on_floor(self, worker: Worker) -> None:
        """A person given work holds the ground they stand on again, if they had left the floor
        (`leaves_floor`)."""
        fp = footprint_of(worker)
        if self.planner is not None and fp is not None and not self.planner.standing(worker.id):
            self.planner.stand(worker.id, self.graph.node_of(worker.at), 0.0, fp, self.now)

    # -- assignment --------------------------------------------------------------------

    def task(
        self,
        role: str,
        at: int,
        near: str,
        body: Callable[[Worker], object],
        *,
        equipment: str | None = None,
    ) -> simpy.Process:
        """Run ``body(worker)`` once a unit of ``role`` is bound to it.

        The task joins its role's queue at ``at`` and the body runs at the instant a unit
        takes it, from wherever that unit then is. A body that is a generator runs as part
        of the process and yields as it goes (phase 3 on); a plain one plans the task's
        future in one go. The process's value is the body's return value.
        """
        env = self.env
        assert env is not None, "no simulation clock: run_simulation creates it"

        def run():
            if at > env.now:
                yield env.timeout(at - env.now)
            req = self.pool.request(env, role, near, equipment=equipment)
            worker = yield req.bound
            worker.free_at = max(worker.free_at, self.now)
            # Moved to this work, or back to its own: the equipment it takes (`shifts.py`).
            yield from self.kit(worker, role)
            result = body(worker)
            if inspect.isgenerator(result):
                result = yield from result
            req.done.succeed()
            return result

        proc = env.process(run())
        self.tasks.append(proc)
        return proc

    def kit(self, worker: Worker, role: str):
        """A process step: the equipment the work of ``role`` needs, on a day that moves people
        between jobs (`shifts.kit`); nothing on any other day."""
        if self.shifts is not None:
            yield from shifts_mod.kit(self, worker, role)

    # -- geometry ----------------------------------------------------------------------

    @property
    def graph(self) -> NavGraph:
        return self.fac.graph

    def zone_of(self, loc_id: str) -> str:
        return self.fac.locations[loc_id].zone

    def move(
        self,
        from_loc: str,
        to_loc: str,
        speed: float,
        *,
        corner_r: float = MHE_CORNER_R,
        at: int | None = None,
        who: Worker | None = None,
    ) -> Move:
        """Shortest path and its duration. The path is baked into the motion event.

        The route is shifted onto the right-hand side of its lane so opposing traffic in an
        aisle or the yard passes rather than interpenetrating, and its corners are given a
        radius. A graph route turns through exact right angles; a lift truck cannot, and
        driving one down the log produced 1,766 findings of equipment pivoting on the spot
        at aisle heads — the single largest class of unphysical motion left on the floor.

        Duration still comes from the graph distance. Rounding shortens the drawn path
        slightly, so the rendered speed comes in a shade under the class limit rather than
        over it, which is the safe direction for an error this small.
        """
        # Powered units square their spur ends (see `keep_right`); rigs and people do not.
        # Side-pickers pull alongside a pick face instead (see `park_alongside`).
        square = who is not None and who.equipment is not None
        alongside = who is not None and who.equipment in ALONGSIDE_EQUIPMENT
        park_start = alongside and self.fac.locations[from_loc].type in ALONGSIDE_STOPS
        park_end = alongside and self.fac.locations[to_loc].type in ALONGSIDE_STOPS

        offset = lane_for(who)
        # A cart's short way in and out of a stand, where two carts work a bay.
        short = alongside and who.equipment == "PICK_CART" and config.active().policy.cart.carts_per_bay == 2
        park = {"lead": CART_ALONGSIDE_LEAD_M, "tail": CART_ALONGSIDE_TAIL_M} if short else {}
        if (offset is None and who is not None and who.equipment not in (None, "AMR")
                and (self.is_robot_bay(from_loc) or self.is_robot_bay(to_loc))):
            # A truck in a robot pick aisle drives down the middle of it. Keeping
            # right, a lift truck runs 0.6 m from the rack, where a robot stands at a bay: it
            # could pass none of them, and robots and trucks each waited for the other to move.
            offset = 0.0

        def lane_of(nodes, first: bool = True, last: bool = True):
            lane = keep_right(nodes, offset=offset, square_ends=(square and first, square and last))
            lane = park_alongside(lane, park_start and first, park_end and last, **park)
            return round_corners(lane, radius=corner_r) if corner_r > 0 else lane

        key = (from_loc, to_loc, speed, corner_r, square, park_start, park_end, offset, short)
        if key not in self._routes:
            points, metres = self.graph.shortest_path(from_loc, to_loc)
            final = lane_of(points)
            # Timed over the polyline the app will actually draw, at class speed. The app
            # walks it uniformly, so the drawn speed is this speed — there is no profile in
            # between the two to keep in step, which is the point.
            self._routes[key] = (final, metres, travel_ms(final, speed))
        final, metres, dur = self._routes[key]
        fp = footprint_of(who)
        if self.planner is not None and fp is not None and at is not None and from_loc != to_loc:
            # A powered unit's move, planned at its departure around every move planned
            # before it. The route may leave the shortest one (a way round that arrives
            # sooner than waiting), so it is drawn from the plan's own nodes.
            def draw(nodes):
                return lane_of(simplify(nodes))

            def corner(came, node, nxt, first, last):
                # One turn of the route as drawn; `first` and `last` say whether it is the
                # turn off the start or onto the goal, which are drawn differently.
                return lane_of([came, node, nxt], first, last)

            shortest = self.graph.shortest_path(from_loc, to_loc)[0]
            start, goal = self.graph.node_of(from_loc), self.graph.node_of(to_loc)
            if start == goal:
                # Two locations on one node — a reserve level and the face below it. The unit
                # does not leave the ground it already holds; there is nothing to plan. It is
                # no longer waiting to leave, either: without this its hold outlived it, and
                # its own next booking of the face began at the hold's end.
                self._leave_face(who.id, at)
                return Move(path=polyline_3d(final, 0.0), dur_ms=dur, metres=metres)
            # Who stands on the way, open-ended? Idle units are asked to move off (one level
            # deep: a unit clearing does not clear others). Units at work move on by
            # themselves, and a mover inside a process waits for them (`go`) rather than
            # search the building for a way past something that has no end time yet.
            blockers = self.planner.standing_on(who.id, fp, final)
            if blockers and self.shifts is not None:
                # Someone standing there who is on a break, gone home or not yet in has left the
                # floor (`leaves_floor`): the ground is free from now.
                away = [o for o in blockers if leaves_floor(self.pool.worker(o)) and self.shifts.away(o, at)]
                for o in away:
                    self.planner.step_off(o, at)
                blockers = [o for o in blockers if o not in away]
            if blockers and self.clear is not None and not self._clearing:
                self._clearing = True
                try:
                    cleared = [o for o in blockers if self.clear(o)]
                finally:
                    self._clearing = False
                if cleared:
                    self._count("cleared the way")
                    blockers = [o for o in blockers if o not in cleared]
            # Only a unit at work — its task ends in the future — is worth waiting for. One that
            # is itself waiting (for freight, for a face, for someone else) may never move off,
            # and two of them waiting on each other stood ten minutes and then drove through
            # each other: 3,846 samples in the ship zone.
            standing = blockers
            blockers = [o for o in standing if self.pool.worker(o).free_at > self.now]
            if self._probing:
                # Except where it stops: a unit standing on the spot this one is going to must
                # leave it first, whatever it is doing. Driven in unplanned
                # ("goal held"), a loader lifted a pallet from under the jack still standing in
                # the lane it had dropped it in — the largest both-standing pair in the ship
                # zone. Two units each standing on the other's goal would wait on each other;
                # `go` gives up after GO_WAIT_MS and drives, counted, as before.
                at_goal = self.planner.standing_on(who.id, fp, final[-2:])
                blockers += [o for o in standing if o in at_goal and o not in blockers]
            # A way round is tried first; waiting is for when there is none.
            # With a unit at work on the shortest route and a mover that can wait for it, only
            # that route is tried: a driver behind a picker waits rather than circling the
            # building, and failed searches of the whole graph were most of the planning time.
            drive = self.planner.drive(
                who.id, fp, start, goal, at, speed, draw, shortest,
                detour=not (blockers and self._probing and not self._patient_out),
                corner=corner, style=(square, park_start, park_end),
                **({"lane": offset} if offset is not None else {}),
            )
            if drive is None and blockers and self._probing:
                self._hold_face(from_loc, who.id)
                return Move(path=polyline_3d(final, 0.0), dur_ms=dur, metres=metres, blocked=blockers)
            self._leave_face(who.id, at)
            if drive is not None:
                points, times = drive
                timeline = [int(t - at) for t in times]
                return Move(path=polyline_3d(points, 0.0), dur_ms=timeline[-1], metres=metres, timeline=timeline)
            if self._probing:
                return Move(path=polyline_3d(final, 0.0), dur_ms=dur, metres=metres, blocked=[])
            # Not placed: it drives as it would have alone, and is still reserved as driven,
            # so nothing planned after it goes through it. Counted by reason in the report.
            self._count("blocked by a unit at work" if blockers else self.planner.failure or "no route")
            arc = [0.0]
            for a, b in zip(final, final[1:]):
                arc.append(arc[-1] + ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5)
            total = arc[-1] or 1.0
            self.planner.record(who.id, fp, final, [at + int(dur * m / total) for m in arc])
        return Move(
            path=polyline_3d(final, 0.0),
            dur_ms=dur,
            metres=metres,
        )

    def travel(self, worker: Worker, to_loc: str, *, at: int | None = None) -> Move:
        if worker.equipment == "PICK_CART":
            return self.move(worker.at, to_loc, worker.speed, corner_r=CART_CORNER_R, at=at, who=worker)
        return self.move(worker.at, to_loc, worker.speed, at=at, who=worker)

    # -- inventory ---------------------------------------------------------------------
    #
    # Balances are time-aware, not running totals. The generator plans work in whatever
    # order is convenient, but the app replays strictly by timestamp — so "how much is
    # here" only has an answer relative to an instant. Asking `on_hand_at(loc, sku, t)`
    # is what stops a wave at 07:00 from drawing on a pallet that inbound does not put
    # away until 11:00.

    @staticmethod
    def key(loc_id: str, sku: str) -> str:
        return f"{loc_id}|{sku}"

    def on_hand_at(self, loc_id: str, sku: str, ts: int) -> int:
        k = self.key(loc_id, sku)
        total = self.inv.get(k, 0)
        for delta_ts, delta in self.deltas.get(k, ()):
            if delta_ts <= ts:
                total += delta
        return total

    def on_hand_final(self, loc_id: str, sku: str) -> int:
        """Balance after every change recorded so far, regardless of when it happens.

        This is available-to-promise, and it is what allocation must size against. Reading
        the balance *at an instant* is right for asking "what is here now", but it is the
        wrong basis for committing stock: work is planned wave by wave while its events
        land across a spread of times, so two draws could each look affordable at their
        own instant and still over-draw the face between them.
        """
        k = self.key(loc_id, sku)
        return (
            self.inv.get(k, 0)
            + sum(delta for _, delta in self.deltas.get(k, ()))
            - self.allocated.get(k, 0)
        )

    def allocate(self, loc_id: str, sku: str, qty: int) -> None:
        """Commit stock to released work that has not picked it yet (negative to release).

        Tasks are bound late, so a tour released at 07:00 may not pick until
        07:20; without this, a replen planned between the two sized against stock the tour
        was about to take, and the face came up short.
        """
        k = self.key(loc_id, sku)
        self.allocated[k] = self.allocated.get(k, 0) + qty

    def take(self, loc_id: str, sku: str, qty: int, ts: int) -> None:
        if qty <= 0:
            return
        have = self.on_hand_at(loc_id, sku, ts)
        if qty > have:
            raise InventoryError(
                f"cannot take {qty} of {sku} from {loc_id} at {ts}: on hand {have}"
            )
        self.deltas.setdefault(self.key(loc_id, sku), []).append((ts, -qty))

    def put(self, loc_id: str, sku: str, qty: int, ts: int) -> None:
        if qty <= 0:
            return
        self.deltas.setdefault(self.key(loc_id, sku), []).append((ts, qty))

    # -- identifiers -------------------------------------------------------------------

    def next_id(self, bucket: str) -> int:
        n = self.counters.get(bucket, 0) + 1
        self.counters[bucket] = n
        return n

    def lpn(self, prefix: str) -> str:
        return f"{prefix}{self.next_id(prefix):06d}"

    # -- randomness ----------------------------------------------------------

    def draw(self, key: str) -> np.random.Generator:
        """A random stream for one task, named by something stable about it.

        One stream for the whole day meant every draw depended on how many were taken
        before it, so any change to the order work is planned in — which the time-ordered
        simulation changes wholesale — redrew everything after it. Seeded from the run
        seed and the task's name instead, a task draws the same numbers whenever it is
        simulated. Keys name the task by what it is (an order line and its face, a pallet's
        place on its trailer), not by an id handed out in emission order.
        """
        return np.random.default_rng([self.seed, zlib.crc32(key.encode())])

    # -- service times -------------------------------------------------------

    def pick_ms(self, key: str) -> int:
        lo, hi = config.active().policy.times.pick_ms
        return int(self.draw(key).uniform(lo, hi))

    def pack_ms(self, key: str) -> int:
        lo, hi = config.active().policy.times.pack_ms
        return int(self.draw(key).uniform(lo, hi))

    def putaway_ms(self, key: str) -> int:
        lo, hi = config.active().policy.times.putaway_ms
        return int(self.draw(key).uniform(lo, hi))

    @staticmethod
    def hoist_ms(level: int) -> int:
        """Time to run the mast to a rack level, at a real hoist speed (~0.6 m/s).

        This is data, not animation: the placing/pulling window at an elevated bay must
        contain the hoist up and back down, and the renderer draws the mast from these
        numbers — the one piece of motion that used to be a client-side smoother rather
        than a function of t.
        """
        ph = config.active().policy.physics
        return int((level * ph.level_height_m / ph.hoist_speed_mps) * 1000)

    def replen_ms(self, key: str) -> int:
        lo, hi = config.active().policy.times.replen_ms
        return int(self.draw(key).uniform(lo, hi))

    def receive_ms(self, key: str) -> int:
        lo, hi = config.active().policy.times.receive_ms
        return int(self.draw(key).uniform(lo, hi))

    def load_ms(self, key: str) -> int:
        """Scan-and-stow cycle for one unit load onto a trailer."""
        lo, hi = config.active().policy.times.load_ms
        return int(self.draw(key).uniform(lo, hi))


#: The people who work a robot zone, each designated to one place in it: a zone
#: associate to a zone, an inductor to a station, where they unload and load robots both, and a
#: palletizer to a group of neighbouring sort lanes.
AMR_POSTS = {"ZONE_PICKER": "zone", "INDUCTOR": "station", "PALLETIZER": "lanes"}


def amr_palletizer_post(lane: int, people: int) -> int:
    """The palletizer who works sort lane ``lane``, of ``people``: the destination lanes shared
    out in neighbouring groups, and the overflow and hospital lanes to the last of them."""
    destinations = sum(1 for l in fac_mod.amr_sort_lanes() if l["kind"] == "destination")
    return lane * people // destinations if lane < destinations else people - 1


def amr_posts(master: MasterData, fac: Facility) -> dict[str, int]:
    """Where each robot-zone person is designated, as an index: the zone, station or drop-off.

    Zone associates take the zones in order, sharing them round when there are more people
    than zones; with ``policy.amr.zones`` off they are left free to pick anywhere in the module.
    """
    if fac_mod.front_module() is None:
        return {}
    out: dict[str, int] = {}
    for role, post in AMR_POSTS.items():
        if fac_mod.AMR_MODULE is None and role != "PALLETIZER":
            # A shuttle module shares the sort lanes and so their palletizers; the
            # zones and robot stations are a robot zone's alone.
            continue
        people = sorted(rid for rid, res in master.resources.items() if res.role == role)
        if role == "ZONE_PICKER" and not config.active().policy.amr.zones:
            continue
        places = fac_mod.amr_zone_count() if post == "zone" else len(people)
        out.update({rid: i % max(1, places) for i, rid in enumerate(people)})
    return out


def build_pool(master: MasterData, fac: Facility, start_at: dict[str, str], now: int) -> Pool:
    workers: dict[str, Worker] = {}
    posts = amr_posts(master, fac)
    for rid, res in master.resources.items():
        workers[rid] = Worker(
            id=rid,
            role=res.role,
            equipment=res.equipment,
            max_level=res.max_level if res.max_level is not None else 0,
            at=start_at[rid],
            free_at=now,
            zone=posts.get(rid),
        )
    return Pool(workers, fac.graph)


def default_start_positions(
    master: MasterData, fac: Facility, charge_bays: dict[str, str] | None = None
) -> dict[str, str]:
    """Deterministic home positions, so run-to-run the same worker starts in the same place.

    A powered unit starts on its charge bay, which is where a shift actually finds one and
    which also makes the opening frame clean: the fallback below spreads workers over
    faces by a stride, and a stride into a list can land two of them on the same face.
    """
    each_faces = sorted(loc.id for loc in fac.locations.values() if loc.type == "EACH_PICK")
    case_faces = sorted(loc.id for loc in fac.locations.values() if loc.type == "CASE_PICK")
    bulk = sorted(loc.id for loc in fac.locations.values() if loc.type == "BULK_RESERVE")
    receiving = sorted(loc.id for loc in fac.locations.values() if loc.type == "RECEIVING")
    packs = sorted(loc.id for loc in fac.locations.values() if loc.type == "PACK" and "-Q" not in loc.id)
    dock_in = sorted(loc.id for loc in fac.locations.values() if loc.type == "DOCK_IN")
    dock_out = sorted(loc.id for loc in fac.locations.values() if loc.type == "DOCK_OUT")
    stage = sorted(loc.id for loc in fac.locations.values() if loc.type == "STAGE")

    home: dict[str, str] = {}
    counters: dict[str, int] = {}
    posts = amr_posts(master, fac)

    def place(rid: str, pool: list[str]) -> None:
        n = counters.get(id(pool), 0)
        counters[id(pool)] = n + 1
        home[rid] = pool[(n * 17) % len(pool)]

    for rid, res in sorted(master.resources.items()):
        if charge_bays and rid in charge_bays:
            home[rid] = charge_bays[rid]
        elif res.equipment == "ORDER_PICKER":
            place(rid, each_faces)
        elif res.role == "PICKER" and res.equipment == "PALLET_JACK":
            place(rid, case_faces)
        elif res.role == "PICKER" and res.equipment == "FORKLIFT":
            place(rid, bulk)
        elif res.role in ("PUTAWAY",):
            place(rid, receiving)
        elif res.role == "REPLEN":
            place(rid, case_faces)
        elif res.role == "PACKER":
            if not packs:
                # A building without a pack line has no bench for one.
                raise fac_mod.LayoutError(
                    f"{rid} is a packer, but this building has no pack line: set the roster's packers to 0"
                )
            place(rid, packs)
        elif res.role == "RECEIVER":
            # The receiving floor, not the doorway. A dock door is a hole in a wall with a
            # trailer backed onto it; parking a receiver there for every idle minute of
            # the day drew a person embedded in the trailer's rear panel.
            place(rid, receiving)
        elif res.role == "LOADER":
            place(rid, dock_out if dock_out else stage)
        elif res.role == "ZONE_PICKER":
            # On a pick stand in their own zone, where they will meet the robots; a bay's point
            # is where a robot parks, so nobody starts the day on one.
            stands = sorted((l for l in fac.locations.values() if l.type == "AMR_PICK_STAND"), key=lambda l: l.id)
            mates = [rid]
            if rid in posts:
                stands = [l for l in stands if fac_mod.amr_zone_of(l) == posts[rid]]
                # Where several keep one zone they start spread along it, no two on one stand.
                mates = sorted(r for r, x in master.resources.items() if x.role == res.role and posts.get(r) == posts[rid])
            spot = (2 * mates.index(rid) + 1) * len(stands) // (2 * len(mates))
            home[rid] = stands[spot].id if stands else each_faces[0]
        elif res.role == "INDUCTOR":
            # At their own station, between the robot's point and the belt.
            stands = sorted(l.id for l in fac.locations.values() if l.type == "AMR_STATION_STAND")
            home[rid] = stands[posts.get(rid, 0) % len(stands)] if stands else packs[0]
        elif res.role == "GTP_PICKER":
            # At their own goods-to-person station, where they stand all day.
            # On a day of shifts the roster may hold more than there are stations, a shift each:
            # they take the stations in turn.
            operators = sorted(r for r, x in master.resources.items() if x.role == "GTP_PICKER")
            staffed = fac_mod.gtp_staffed(min(len(operators), len(fac_mod.ASRS_MODULE["plan"]["station_xs"])))
            home[rid] = fac_mod.gtp_station_id(staffed[operators.index(rid) % len(staffed)])
        elif res.role == "DECANTER":
            operators = sorted(r for r, x in master.resources.items() if x.role == "DECANTER")
            home[rid] = fac_mod.decant_station_id(operators.index(rid) % len(fac_mod.ASRS_MODULE["plan"]["decant_zs"]))
        elif res.role == "PALLETIZER":
            # At the end of the first lane of their group.
            post = posts.get(rid, 0)
            people = sum(1 for r in master.resources.values() if r.role == "PALLETIZER")
            lane = next(k for k in range(len(fac_mod.amr_sort_lanes())) if amr_palletizer_post(k, people) == post)
            home[rid] = fac_mod.amr_sort_stand_id(lane)
        else:
            place(rid, receiving)
    roles = {res.role for res in master.resources.values()}
    if "ROBOT" in roles and "PALLETIZER" not in roles:
        # A robot zone's cartons leave by its sort lanes, and a pallet there is built by hand.
        raise fac_mod.LayoutError("robots need palletizers at the sort lanes: set the roster's palletizers")
    return home
