"""Collaborative robot picking in a robot pick module.

The module (``facility.AMR_MODULE``) is a designated zone: aisles of people-height pick
shelving, each backed onto a reserve aisle. Its associates are designated, one to a zone of it
for the day, and robots come to them, many to many:

1. **Induct.** A robot pulls into a station at the front of the module's apron. The station's
   associate takes the most urgent jobs waiting, by ship-by time, as many as the robot
   carries, labels a carton built ahead for each and loads them.
2. **Picks.** The robot drives its stops in sequence, bay to bay and zone to zone, parks at each
   bay and waits. The zone's associate steps over from wherever they are in it, picks each line
   into its carton and confirms. A short is accepted: the associate confirms what the slot holds
   and the carton goes on without the rest.
3. **Drop-off.** Back at a station, its associate takes each carton off, closes it and sets it
   on the takeaway belt in one motion, then loads the robot's next cartons there. The belt
   carries each carton over the main aisle to the sorter, which diverts it onto its carrier's
   pallet; from there it goes to staging and the trailer as packed cartons do. A
   robot-picked carton never passes through a pack bench.

Jobs wait on a board. A wave's release puts each order's lines on it as one carton and queues
enough robot missions to carry them, bound late to the robot that can start soonest.
A mission takes its jobs only when its robot reaches the induct, so the most urgent work goes
first however the robots happened to be bound. Between missions a robot is an ordinary powered
unit (``flows/equipment.py``): it takes the next mission if one is queued, or parks to charge.

On the store book an order runs to dozens of lines, so a wave's release cartonizes it as the
cart building's does (`flows/cartpick.py`): its lines in the pick loop's order, into the carton
a goods-to-person station fills, each carton a job on the board, and a line split over two
cartons confirmed in parts. On a day released by truck the robots tell the release plan when
their released work has run out (`flows/release.py`). On a day of shifts a zone is worked by
those of its associates who are on shift, and by anyone while none of them is at work; a station
is open while its own inductor is on shift, and robots go to the open ones (`_stations`).

With ``policy.amr.cells`` each associate keeps a cell of their zone, a run of neighbouring bays,
and the robots come to them (`shifts.cell_of`): a robot goes first to the bay of its own whose
cell has the fewest robots waiting (`_quietest`), and its associate is called when it stands at
the bay, so nobody walks the length of a zone to a robot or stands waiting for one to drive up.
Of the robots waiting in their cell an associate takes the nearest, unless one has waited much
longer (`CELL_WALK_WEIGHT`), and with none waiting there picks for one waiting in the cell next
to it (`Shifts.helps_post`). Whoever stands free at the bay a robot comes to picks for it, whose
cell it is or not (`sim.Pool`).

Who is the actor of each event follows who did the work. A robot's travel and its state are its
own events and its mission's ledger row; a mission that finds no job left at its induct books
the drive there, with no cartons. Loading, picking and unloading are a person's events
and that person's ledger rows, each naming the robot, so the ledger stays a partition of the
log and every person in the zone books the work they did.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field

import simpy

import config
import facility as fac_mod
import pallet as pallet_mod
import shifts as shifts_mod
from sim import AMR_CORNER_R, GO_RECHECK_MS, SimContext, Worker


def robots_on() -> bool:
    return config.active().policy.roster.robots > 0


@dataclass(order=True)
class Job:
    """One carton's work: an order's each lines, waiting on the board by ship-by time."""

    ship_by: int
    seq: int
    order: object = field(compare=False)
    lines: list = field(compare=False)
    wave_id: str = field(compare=False)
    #: On the store book, where the job is one of its order's cartons: (order line, units of it
    #: that go in this carton, where they are picked). None on any other book, where the job is
    #: the order's lines whole.
    picks: list | None = field(compare=False, default=None)
    #: Which of its order's cartons this is, counted from 0.
    carton: int = field(compare=False, default=0)


def cartonizes() -> bool:
    """Whether a wave's release cartonizes each order: on the store book, whose orders run to
    dozens of lines. On any other book an order is one carton, as it was."""
    return config.active().world.demand.book == "store"


def _board(ctx: SimContext) -> list[Job]:
    if not hasattr(ctx, "_amr_board"):
        ctx._amr_board = []
        #: Missions queued for a robot, or bound to one on its way to an induct, that have not
        #: yet taken their jobs.
        ctx._amr_queued = 0
        #: Parts of each order line still to confirm, and how many have been: on the store book
        #: a line split over two cartons confirms in parts, as it does on a cart.
        ctx._amr_parts_left, ctx._amr_parts_done = {}, {}
    return ctx._amr_board


def release(ctx: SimContext, *, orders, lines_of: dict, wave_id: str, at: int, pack_line, strategy) -> None:
    """Put a wave's each lines on the board, a carton per order, and queue missions to carry them.

    Stock is committed as the work is released, as a picker's tour commits it, so replenishment
    planned meanwhile sizes against what the robots are about to take.
    """
    from flows.outbound import _allocate, _stops_for

    board = _board(ctx)
    added = 0
    for order in orders:
        lines = lines_of.get(order.id) or []
        if cartonizes():
            added += _release_cartons(ctx, order, lines, wave_id)
            continue
        if not lines:
            continue
        _allocate(ctx, _stops_for(ctx, lines))
        heapq.heappush(board, Job(order.ship_by, ctx.next_id("AMRJOB"), order, lines, wave_id))
        added += 1
    if ctx.restock is not None:
        # Replenished in layers: a face the released work takes under its minimum needs its
        # min, and one it takes below nothing is hot (`flows/restock.py`).
        for face, sku in sorted({(stop.loc_id, stop.payload.sku) for order in orders for stop in
                                 _stops_for(ctx, lines_of.get(order.id) or [])}):
            ctx.restock.check(face, sku)
    inducts = sorted(loc.id for loc in ctx.fac.locations.values() if loc.type == "AMR_STATION")
    per = config.active().policy.amr.containers
    for i in range(-(-added // per)):
        ctx._amr_queued += 1
        ctx.task(
            "ROBOT",
            at,
            inducts[i % len(inducts)],
            lambda robot: _mission(ctx, robot=robot, pack_line=pack_line, strategy=strategy),
            equipment="AMR",
        )


def _release_cartons(ctx: SimContext, order, lines: list, wave_id: str) -> int:
    """A store order's each lines to the board as cartons; returns how many. Cartonized in the
    order the robot will reach the lines, with the carton a cart and a goods-to-person station
    fill (`flows/asrs.py::cartonize`), so the three buildings face the same cartons as near as
    their pick paths allow. Each carton's stock is committed as it is released."""
    from flows import asrs as asrs_flow
    from flows.outbound import _stops_for

    if not lines:
        if ctx.trucks is not None:
            ctx.trucks.released_order(order.id, 0)
        return 0
    stops = pick_sequence(ctx, _stops_for(ctx, lines))
    slot_of = {stop.payload.id: stop.loc_id for stop in stops}
    content = asrs_flow.cartonize([(stop.payload, stop.payload.qty) for stop in stops], ctx.master.skus, config.active().policy.asrs)
    if ctx.trucks is not None:
        # Its truck now knows how many of its cartons this store's order makes.
        ctx.trucks.released_order(order.id, len(content))
    for n, picks in enumerate(content):
        for line, qty in picks:
            ctx.allocate(slot_of[line.id], line.sku, qty)
            ctx._amr_parts_left[line.id] = ctx._amr_parts_left.get(line.id, 0) + 1
        heapq.heappush(_board(ctx), Job(
            order.ship_by, ctx.next_id("AMRJOB"), order, [line for line, _ in picks], wave_id,
            picks=[(line, qty, slot_of[line.id]) for line, qty in picks], carton=n,
        ))
    return len(content)


def idle(ctx: SimContext) -> bool:
    """Whether the robots have run out of released work: one stands idle and no mission is
    queued for the board."""
    _board(ctx)
    return ctx._amr_queued == 0 and any(
        ctx.pool.is_idle(w) and ctx.disruptions.worker_available(w.id, w.role, w.equipment, ctx.now)
        for w in ctx.pool.of_role("ROBOT")
    )


def _uniform_ms(ctx: SimContext, span: tuple[int, int], key: str) -> int:
    lo, hi = span
    return int(ctx.draw(key).uniform(lo, hi))


def _pick_ms(ctx: SimContext, job: Job, stop, qty: int) -> int:
    """The associate's time for one pick into a robot's carton. On the store book each further
    unit of the line adds the cart building's time for one (``times.cart_unit_ms``): taking a
    unit from the slot and putting it to the carton is the same motion at a cart and at a
    robot. On any other book a pick is one draw whatever its units, as it was."""
    times = config.active().policy.times
    if job.picks is None:
        return _uniform_ms(ctx, times.amr_pick_ms, f"amr-pick:{stop.payload.id}:{stop.loc_id}")
    key = f"amr-pick:{stop.payload.id}:{stop.loc_id}:{job.carton}"
    return _uniform_ms(ctx, times.amr_pick_ms, key) + times.cart_unit_ms * (qty - 1)


def _points(ctx: SimContext) -> tuple[dict, dict]:
    """The robots' stopping points as resources, and which point each robot holds.

    One unit to a stopping point (a bay or a station), claimed before it leaves for
    it and freed the moment any planned move takes it off, whichever flow moved it. A bay is one
    point however many slots it holds: every slot is picked from the same place in the aisle.
    A truck replenishing a bay claims it the same way (`claim_bays`).
    """
    if not hasattr(ctx, "_amr_points"):
        ctx._amr_points, ctx._amr_holding = {}, {}

        def left(owner: str, at: int) -> None:
            for point, claim in ctx._amr_holding.pop(owner, ()):
                if claim is not None:
                    ctx._amr_points[point].release(claim)

        ctx.on_leave_point = left
    return ctx._amr_points, ctx._amr_holding


def truck_bays(loc_id: str) -> list[str]:
    """The robot bays a truck replenishing this slot takes: its own and the one across the aisle.

    Nosed in at a bay, a lift truck spans most of a 4.1 m aisle, and turning in or out sweeps
    the robot stop opposite. In loop order (`pick_sequence`: the east side before the west at
    one place in an aisle), so a truck waiting for the second holds only a bay the robot on
    the second never needs.
    """
    bay = fac_mod.amr_bay(loc_id)
    aisle, side, face = int(bay[1:3]), bay[3], bay[4:]
    across = f"A{aisle + 1:02d}W{face}" if side == "E" else f"A{aisle - 1:02d}E{face}"
    return sorted([bay, across], key=lambda b: b[3])


def claim_bays(ctx: SimContext, loc_id: str):
    """Wait for a truck's robot bays to be free and claim them, in order. A process step.

    A truck replenishing a bay in the module takes its turn with the robots, so no robot is
    sent to a bay a truck is working at, and no truck drives onto a robot standing there.
    Returns [(bay, claim)].
    """
    env = ctx.env
    points, _ = _points(ctx)
    out = []
    for bay in truck_bays(loc_id):
        claim = points.setdefault(bay, simpy.Resource(env, capacity=1)).request()
        if not claim.triggered:
            yield claim
        out.append((bay, claim))
    return out


def hold_bays(ctx: SimContext, owner: str, claims: list) -> None:
    """The unit now stands at the bays it claimed; its next move frees them (`_points`)."""
    _, holding = _points(ctx)
    holding[owner] = list(claims)


def _drive(ctx: SimContext, robot: Worker, to_loc: str, hold_ms: int, refs: dict, mission: dict, claim=None):
    """Drive the robot to ``to_loc``, leaving so it arrives when the point is free.

    A process step. Returns (arrived, work_at, starve_ms, queue_ms). With the robot already
    there, the point is booked from now and nothing moves.

    The robot waits where it stands until the point is its own, for as long as that takes. A
    robot only ever waits so while it holds a bay for a bay further along the loop, or for a
    station, which no robot standing at one waits on (`_mission`), so every wait ends. It used
    to give up after `GO_WAIT_MS` and go anyway, which put two robots on one bay.
    """
    if robot.at == to_loc:
        work = ctx.face_slot(to_loc, ctx.now, hold_ms)
        return ctx.now, work, 0, max(0, work - ctx.now)
    env = ctx.env
    points, holding = _points(ctx)
    key = fac_mod.amr_bay(to_loc)
    if claim is None:
        claim = points.setdefault(key, simpy.Resource(env, capacity=1)).request()
    if not claim.triggered:
        yield claim
    src = robot.at
    leg, work, starve, queue = yield from ctx.approach(
        to_loc, hold_ms,
        lambda t: ctx.move(src, to_loc, robot.speed, corner_r=AMR_CORNER_R, at=t, who=robot),
    )
    # Planning that move freed the point the robot left (`_points`); this one is now its own.
    holding[robot.id] = [(key, claim)]
    event = ctx.log.emit(
        ts=leg.start,
        type="AMR_MOVE",
        actor_id=robot.id,
        refs=refs,
        from_loc=src,
        to_loc=to_loc,
        dur_ms=leg.dur_ms,
        payload={**leg.motion, "kind": "AMR", "equipment": "AMR", "amrState": "travel"},
    )
    mission["events"].append(event["id"])
    mission["travel"] += leg.dur_ms
    mission["start"] = min(mission["start"], leg.start)
    robot.at = to_loc
    return leg.start + leg.dur_ms, work, starve, queue


def _claim_any(ctx: SimContext, candidates: list[str], *, robot: Worker | None = None,
               refs: dict | None = None, mission: dict | None = None):
    """Claim whichever of these points frees first; ties go to the earlier in the list.

    A process step returning (point, claim). A station is a stop a robot can make at any of
    several, and insisting on one closes cycles: a robot waiting for station 1 while the robot
    on it waits for the bay the first one blocks. Taking any free one breaks it where it starts.

    Given the ``robot``, one that finds none free now waits for one on its own home spot rather
    than where it stands, so it holds nothing another robot needs while it waits.
    """
    env = ctx.env
    points, _ = _points(ctx)
    claims = [(loc, points.setdefault(loc, simpy.Resource(env, capacity=1)).request()) for loc in candidates]
    chosen = next(((loc, c) for loc, c in claims if c.triggered), None)
    if chosen is None:
        home = ctx.charge_bays.get(robot.id) if robot is not None else None
        if home is not None and robot.at != home:
            parked, _, _, _ = yield from _drive(ctx, robot, home, 0, refs, mission)
            if parked > ctx.now:
                yield env.timeout(parked - ctx.now)
        if home is not None:
            ctx.hold_point(home, robot.id)
        got = yield env.any_of([c for _, c in claims])
        chosen = next((loc, c) for loc, c in claims if c in got)
    for loc, c in claims:
        if c is chosen[1]:
            continue
        if c.triggered:
            points[loc].release(c)
        else:
            c.cancel()
    return chosen


def _claim_free(ctx: SimContext, candidates: list[str]):
    """Claim the first of these points that is free now: (point, claim), or None. It never waits."""
    points, _ = _points(ctx)
    for loc in candidates:
        point = points.setdefault(loc, simpy.Resource(ctx.env, capacity=1))
        if point.count == 0 and not point.queue:
            return loc, point.request()
    return None


def _nearest(ctx: SimContext, kind: str, here: str) -> list[str]:
    """Points of a kind, nearest the robot first."""
    x, _, z = ctx.fac.locations[here].pos
    return [
        loc.id
        for loc in sorted(
            (l for l in ctx.fac.locations.values() if l.type == kind),
            key=lambda l: (abs(l.pos[0] - x) + abs(l.pos[2] - z), l.id),
        )
    ]


def _station_for(ctx: SimContext, robot: Worker, refs: dict, mission: dict):
    """A station for a full robot, and its claim on it: a process step.

    A free station, nearest first. With none free, the robot takes the front-most free place in
    the shortest station queue, leaves its bay, and moves up place by place to the station, so
    it waits off the pick aisles rather than holding a bay someone else needs. A robot in a
    queue waits only for the place ahead or the station, which frees when the robot on it is
    inducted and leaves, so every queue moves. With every place taken it waits at its bay for
    whichever station frees first, as before there were queues.
    """
    points, _ = _points(ctx)
    env = ctx.env
    stations = _stations(ctx, robot.at)

    def point(loc: str) -> simpy.Resource:
        return points.setdefault(fac_mod.amr_bay(loc), simpy.Resource(env, capacity=1))

    for station in stations:
        if point(station).count == 0 and not point(station).queue:
            return station, point(station).request()
    places = {st: [fac_mod.amr_queue_id(st, q) for q in range(len(fac_mod.AMR_APRON_DZ["queue"]))] for st in stations}

    def waiting(st: str) -> int:
        return sum(1 for q in places[st] if point(q).count or point(q).queue)

    open_ = [st for st in stations if waiting(st) < len(places[st])]
    if not open_:
        return (yield from _claim_any(ctx, stations))
    station = min(open_, key=lambda st: (waiting(st), stations.index(st)))
    j = next(i for i, q in enumerate(places[station]) if not (point(q).count or point(q).queue))

    def reach(place: str, claim=None):
        # It moves up only from where it stands: each move waits for the robot to arrive.
        arrived, _, _, _ = yield from _drive(ctx, robot, place, 0, refs, mission, claim=claim)
        if arrived > env.now:
            yield env.timeout(arrived - env.now)

    yield from reach(places[station][j], point(places[station][j]).request())
    for ahead in reversed(places[station][:j]):
        yield from reach(ahead)
    claim = point(station).request()
    yield claim
    return station, claim


def _person(ctx: SimContext, role: str, stand: str, zone: int | None = None, until: int | None = None,
            look_again: bool = False):
    """Call the person of a role who can be at a stand soonest. A process step.

    Returns (person, called_at, walk_event or None, walk_ms, arrives_at). Designated people are
    called only to their own post (``zone``): a zone associate within their zone, an inductor
    at their station. They walk on foot, planned among the robots (`sim.PLANNED_ROLES`).

    Nobody is called to a stand someone is still working at: called while it was busy, a
    second person walked up and waited on top of the first.

    ``until`` is when the only person who can come goes home (`_leaves`). The call is taken back
    then if no one has taken it (`Pool.withdraw`), and the step returns None: left waiting, it
    would wait for good, and the day would never close.

    With ``look_again`` the stand is looked at again at least every GO_RECHECK_MS while the call
    waits for it, as `SimContext.approach` does: a stand held by someone waiting to leave it
    frees when they go, which no one knows in advance. Slept through, such a hold kept a robot
    standing ten minutes at a bay whose stand was free. The robots' picks ask for it. A station
    and a sort lane are looked at once, as they were.
    """
    env = ctx.env
    free = ctx.face_peek(stand, ctx.now)
    while free > ctx.now:
        yield env.timeout(min(free - ctx.now, GO_RECHECK_MS) if look_again else free - ctx.now)
        free = ctx.face_peek(stand, ctx.now) if look_again else ctx.now
    if until is not None and ctx.now >= until:
        return None
    req = ctx.pool.request(env, role, stand, zone=zone)
    if until is not None and not req.bound.triggered:
        def gone_home(_event) -> None:
            if ctx.pool.withdraw(req):
                req.bound.succeed(None)

        env.timeout(until - ctx.now).callbacks.append(gone_home)
    person = yield req.bound
    if person is None:
        return None
    if ctx.shifts is not None:
        # Back from a break, or in for their shift: on the floor again (`sim.leaves_floor`).
        ctx.on_floor(person)
    # Moved here from other work, or back to its own: the equipment it takes (`shifts.py`).
    yield from ctx.kit(person, role)
    called = ctx.now
    walk_event, walk_ms, there = None, 0, called
    if person.at != stand:
        src = person.at
        walk = yield from ctx.go(lambda t: ctx.move(src, stand, person.speed, at=t, who=person))
        walk_ms = walk.dur_ms
        there = walk.start + walk.dur_ms
        walk_event = ctx.log.emit(
            ts=walk.start,
            type="PICK_MOVE",
            actor_id=person.id,
            refs={},
            from_loc=person.at,
            to_loc=stand,
            dur_ms=walk_ms,
            payload={**walk.motion, "pickType": "EACH", "role": role, "equipment": person.equipment},
        )
        person.at = stand
    # Done at once: the person's own process waits out `free_at` before taking more work.
    req.done.succeed()
    person.free_at = max(person.free_at, there)
    return person, called, walk_event, walk_ms, there


def _post_of(ctx: SimContext, role: str, point: str) -> "int | shifts_mod.LanePost | None":
    """The post a point belongs to, for the role designated to it; None leaves anyone free.

    On a day of shifts a zone is its own associates' among those on shift, and one none of whose
    associates is at work, all on a break or none on this shift, is anyone's
    (`Shifts.fits_post`): left to its own people alone it would stand unpicked meanwhile, with
    robots waiting at its bays. With ``policy.amr.cells`` the post says where along its zone the
    point is, and the pick is its cell's own associate's while they are at work. A station is
    its inductor's alone (`_staffed`)."""
    if not any(w.zone is not None for w in ctx.pool.of_role(role)):
        return None
    if role == "ZONE_PICKER":
        zone, _, place = _place(ctx, fac_mod.amr_bay(point))
        if ctx.shifts is None:
            return zone
        if not config.active().policy.amr.cells:
            return shifts_mod.LanePost(role, zone, None)
        return shifts_mod.LanePost(role, zone, None, place, CELL_WALK_WEIGHT)
    return int(point.rsplit("-", 1)[1]) - 1


def _place(ctx: SimContext, bay: str) -> tuple[int, int, tuple[int, int]]:
    """A bay's zone, its pick aisle, and where along the zone it stands
    (`facility.amr_zone_of`, `facility.amr_bay_place`)."""
    if not hasattr(ctx, "_amr_places"):
        ctx._amr_places = {}
    if bay not in ctx._amr_places:
        stand = ctx.fac.locations[fac_mod.amr_pick_stand_id(bay)]
        zone = fac_mod.amr_zone_of(stand)
        ctx._amr_places[bay] = (zone, zone // fac_mod.AMR_MODULE["sections"], fac_mod.amr_bay_place(stand))
    return ctx._amr_places[bay]


def _stops(ctx: SimContext) -> dict[str, str]:
    """The bay each robot stands at or is on its way to with picks still to make there."""
    if not hasattr(ctx, "_amr_stops"):
        ctx._amr_stops = {}
    return ctx._amr_stops


#: How many seconds of a robot's wait a second of the associate's walk to it counts for, when
#: an associate chooses among the robots waiting for them (``policy.amr.cells``,
#: `shifts.LanePost`). At 1, as every other post counts it, the robot that had waited longest
#: went first and the associate crossed their cell to it past robots standing next to them. At
#: this weight the nearest goes first, and a robot further off is passed over only by one that
#: came less than eight times the difference in the walk after it: a minute or two across a
#: cell, so none is left standing. On the store day with 34 robots and 20 associates the walk
#: fell from 10.3 s to 9.8 s a stop and a robot's wait for its associate from 44 s to 40 s, and
#: the last pick of the day came 20 minutes sooner.
CELL_WALK_WEIGHT = 8

#: A robot leaves the pick aisle it is in for a cell of another only when more than this many
#: fewer robots wait there: a bay in another aisle counts this many robots more, and at the same
#: count the bay in its own aisle comes first (``policy.amr.cells``, `_quietest`). The drive
#: round to another aisle takes about as long as two robots ahead take to be picked: on the
#: store day 53 s, against 12 s to a bay in the same aisle and 32 s a stop. Going wherever the
#: fewest waited, a robot changed aisle 7.7 times a mission where the loop changes 4 times, and
#: drove 11 minutes of a 36 minute mission; counting the change, 8 minutes.
AISLE_CHANGE_ROBOTS = 2


def _quietest(ctx: SimContext, bays: list[str], here: str | None = None) -> list[str]:
    """These bays with those whose cell has the fewest robots waiting first; the order they came
    in decides between equals (``policy.amr.cells``).

    An associate keeps to their cell, so a robot that went on round the loop to a cell where
    three stood waiting, past one whose associate stood idle, wasted both. Robots count from
    when they set off for a bay until the last pick there. A cell whose associate is on a break
    is picked by the zone's others between their own robots, so it counts every robot in the
    zone, shared over those of its associates who are at work.

    From a bay (``here``) a bay in another pick aisle counts `AISLE_CHANGE_ROBOTS` more, and
    comes after one in its own aisle that counts the same.
    """
    now, shifts = ctx.now, ctx.shifts
    crews: dict[int, tuple[list, int]] = {}

    def cell(bay: str) -> tuple[int, int, int, list]:
        zone, _, place = _place(ctx, bay)
        if zone not in crews:
            crew = shifts.zone_crew("ZONE_PICKER", zone, now)
            crews[zone] = (crew, sum(1 for p in crew if shifts.available(p.id, now)))
        crew = crews[zone][0]
        index, cells = shifts_mod.cell_of(place, len(crew))
        return zone, index, cells, crew[index::cells]

    waiting: dict[tuple[int, int], int] = {}
    for bay in _stops(ctx).values():
        zone, index, _, _ = cell(bay)
        waiting[(zone, index)] = waiting.get((zone, index), 0) + 1
    aisle = _place(ctx, here)[1] if here is not None else None

    def rank(bay: str) -> tuple[float, bool]:
        zone, index, cells, own = cell(bay)
        if any(shifts.available(p.id, now) for p in own):
            robots = waiting.get((zone, index), 0)
        else:
            robots = sum(waiting.get((zone, c), 0) for c in range(cells)) / max(1, crews[zone][1])
        away = aisle is not None and _place(ctx, bay)[1] != aisle
        return (robots + AISLE_CHANGE_ROBOTS * away, away)

    return sorted(bays, key=rank)


def _next_bay(ctx: SimContext, robot: Worker, points: list[str], left: list[int], here: int | None,
              refs: dict, mission: dict):
    """The next of a robot's bays, and its claim on it: a process step returning (index, claim).

    ``points`` are its stops in the pick loop's order (`pick_sequence`), ``left`` the indices
    of those still to make, and ``here`` the one it stands at, None when it comes from a station.

    Loaded, the robot joins the loop at whichever of its bays is free, nearest first: every
    robot starting at the front of the loop queued the whole wave for its first few bays.
    Nothing free, it waits at home, not on the station. From a bay it goes on to the next of its
    bays that is free now, those further along the loop before those behind it, passing over a
    bay another robot holds. With none free it waits where it stands, but only ever for a bay
    further along the loop: a robot waiting at a bay for one behind it closed a ring with the
    robots waiting for the bay it held. For a bay behind it, it waits at home holding nothing.

    With cells, a free bay whose cell has fewer robots waiting comes first (`_quietest`). Which
    bays it may wait for, and where, is the same.
    """
    cells = config.active().policy.amr.cells
    bays = [fac_mod.amr_bay(point) for point in points]
    if here is None:
        x, _, z = ctx.fac.locations[robot.at].pos

        def far(k: int) -> tuple:
            px, _, pz = ctx.fac.locations[points[k]].pos
            return (abs(px - x) + abs(pz - z), k)

        free = [bays[k] for k in sorted(left, key=far)]
        bay, claim = yield from _claim_any(
            ctx, _quietest(ctx, free) if cells else free, robot=robot, refs=refs, mission=mission,
        )
        return bays.index(bay), claim
    ahead, behind = [k for k in left if k > here], [k for k in left if k < here]
    free = [bays[k] for k in ahead + behind]
    taken = _claim_free(ctx, _quietest(ctx, free, bays[here]) if cells else free)
    if taken is None and ahead:
        taken = yield from _claim_any(ctx, [bays[k] for k in ahead])
    elif taken is None:
        taken = yield from _claim_any(ctx, [bays[k] for k in behind], robot=robot, refs=refs, mission=mission)
    bay, claim = taken
    return bays.index(bay), claim


def _inductor_of(ctx: SimContext, station: str) -> Worker | None:
    """The inductor designated to a station, if the roster has one for it."""
    post = _post_of(ctx, "INDUCTOR", station)
    return next((w for w in ctx.pool.of_role("INDUCTOR") if w.zone == post), None)


def _staffed(ctx: SimContext, station: str) -> bool:
    """Whether the station's inductor is there to work it: on the roster and, on a day of
    shifts, in their shift's hours or working on past the last shift's end."""
    inductor = _inductor_of(ctx, station)
    if inductor is None:
        return False
    person = ctx.shifts.person(inductor.id) if ctx.shifts is not None else None
    return person is None or person.start <= ctx.now < person.end or (person.overtime and ctx.now >= person.end)


def _stations(ctx: SimContext, here: str) -> list[str]:
    """The stations a robot standing ``here`` may be sent to now, nearest first.

    An inductor keeps to their own station: its stand is reached only across the robot's point,
    so nobody covers a station for someone else. A station is open while its inductor is on
    shift. One whose inductor is on a break is passed over while another is open, and with none
    open the robot goes to one whose inductor is still to come in and waits there. If the
    inductor goes home before they can come to it, the robot moves on (`_move_on`)."""
    stations = _nearest(ctx, "AMR_STATION", here)
    if not any(w.zone is not None for w in ctx.pool.of_role("INDUCTOR")):
        return stations
    staffed = [st for st in stations if _staffed(ctx, st)]
    if ctx.shifts is None:
        return staffed or stations
    ready = [st for st in staffed if ctx.shifts.available(_inductor_of(ctx, st).id, ctx.now)]
    # With none open, one whose inductor is still to come in, before one whose inductor has gone.
    coming = [st for st in stations if _inductor_of(ctx, st) is not None and not _gone(ctx, st)]
    return ready or staffed or coming or stations


def _leaves(ctx: SimContext, station: str) -> int | None:
    """When the station's own inductor goes home, on a day of shifts: their shift's end. None
    where no one keeps the station, on a day without shifts, and for the last shift's inductor,
    who works on."""
    if ctx.shifts is None or not any(w.zone is not None for w in ctx.pool.of_role("INDUCTOR")):
        return None
    inductor = _inductor_of(ctx, station)
    return ctx.shifts.leaves_at(inductor.id) if inductor is not None else None


def _gone(ctx: SimContext, station: str) -> bool:
    """Whether the station's inductor has gone home for the day."""
    leaves = _leaves(ctx, station)
    return leaves is not None and ctx.now >= leaves


def _move_on(ctx: SimContext, robot: Worker, refs: dict, mission: dict, hold_ms: int = 0):
    """From a station whose inductor went home before they could come to the robot, to one that
    is open. A process step returning (station, arrived, work_at)."""
    stations = [st for st in _stations(ctx, robot.at) if st != robot.at]
    if not stations or all(_gone(ctx, st) for st in stations):
        raise RuntimeError(f"no station has an inductor left to work it: {robot.id} waits at {robot.at} with its cartons")
    ctx.hold_point(robot.at, robot.id)
    station, claim = yield from _claim_any(ctx, stations, robot=robot, refs=refs, mission=mission)
    arrived, work, _, _ = yield from _drive(ctx, robot, station, hold_ms, refs, mission, claim=claim)
    if arrived > ctx.now:
        yield ctx.env.timeout(arrived - ctx.now)
    return station, arrived, work


def _drop_off(ctx: SimContext, *, robot: Worker, station: str, claim, unload_ms: int, cartons: list[dict],
              refs: dict, wave_refs: dict, mission: dict):
    """Drive to a station the robot has claimed and hand its cartons over there. A process step
    returning (station, handed): where they came off, and what `_handover` returned there.

    A robot whose station's inductor went home before they could come goes on to a station that
    is open, once it is at this one. The inductor is called as the robot sets off for the
    station, so it may still be on its way: sent on at once, it was driving to two stations at a
    time."""
    arrived, work, _, _ = yield from _drive(ctx, robot, station, unload_ms, refs, mission, claim=claim)
    while True:
        handed = yield from _handover(
            ctx, robot=robot, point=station, kind="AMR_DROPOFF", ms=unload_ms, cartons=cartons,
            arrived=arrived, work=work, refs=wave_refs, mission=mission,
        )
        if handed is not None:
            return station, handed
        if arrived > ctx.now:
            yield ctx.env.timeout(arrived - ctx.now)
        station, arrived, work = yield from _move_on(ctx, robot, refs, mission, hold_ms=unload_ms)


def _closed(ctx: SimContext, station: str):
    """Whether a robot with a claim on this station must go on to another: on a day of shifts,
    its inductor's shift is over while another station is open. A process step. It first waits
    out the last handover at the station's stand, so that this check and the call for the
    inductor (`_person`) fall in the same instant."""
    if ctx.shifts is None:
        return False
    free = ctx.face_peek(fac_mod.amr_station_stand_id(station), ctx.now)
    if free > ctx.now:
        yield ctx.env.timeout(free - ctx.now)
    return not _staffed(ctx, station) and any(_staffed(ctx, st) for st in _nearest(ctx, "AMR_STATION", station))


def _handover(ctx: SimContext, *, robot: Worker, point: str, kind: str, ms: int, cartons: list[dict],
              arrived: int, work: int, refs: dict, mission: dict):
    """The station's person loads or unloads the robot. A process step.

    Returns (end, person, book): ``book(extra_event_ids)`` writes the person's ledger row, so
    the caller can add the events it emits for the cartons during the handover. Returns None if
    the station's inductor went home before they could come, and the robot must go to another
    station (`_move_on`).
    """
    # The station's own associate both unloads and loads a robot.
    role = "INDUCTOR"
    stand = fac_mod.amr_station_stand_id(point)
    called_in = yield from _person(ctx, role, stand, zone=_post_of(ctx, role, point), until=_leaves(ctx, point))
    if called_in is None:
        return None
    person, called, walk_event, walk_ms, there = called_in
    # Booked for the work as it will really happen, so nobody else is called to the stand meanwhile.
    start = ctx.face_slot(stand, max(arrived, work, there), ms)
    end = start + ms
    event = ctx.log.emit(
        ts=start,
        type=kind,
        actor_id=person.id,
        refs=refs,
        from_loc=stand,
        to_loc=stand,
        dur_ms=ms,
        payload={"robot": robot.id, "cartons": cartons, "robotTop": config.active().policy.amr.top},
    )
    person.free_at = max(person.free_at, end)
    ctx.face_slot(point, end, 0)
    mission["handle"] += ms
    mission["start"] = min(mission["start"], start)
    ledger_type = "INDUCT" if kind == "AMR_INDUCT" else "DROPOFF"

    def book(extra: list[str] = (), until: int | None = None) -> None:
        ctx.log.ledger(
            id=f"{'IND' if ledger_type == 'INDUCT' else 'DRP'}-{mission['id']}",
            type=ledger_type,
            status="DONE",
            operator_id=person.id,
            equipment_id="AMR",
            wave_id=refs.get("waveId"),
            sku="",
            qty=len(cartons),
            lpn=cartons[0]["lpn"] if cartons else None,
            from_loc=stand,
            to_loc=point,
            zone=ctx.zone_of(point),
            assigned_ts=called,
            start_ts=start,
            end_ts=max(end, until or end),
            travel_ms=walk_ms,
            handle_ms=ms,
            event_ids=[e["id"] for e in (walk_event, event) if e is not None] + list(extra),
        )

    return end, person, book


def _idle(ctx: SimContext, robot: Worker, refs: dict, mission: dict, *, at: int, where: str) -> None:
    event = ctx.log.emit(
        ts=at, type="AMR_STATE", actor_id=robot.id, refs=refs, from_loc=where,
        payload={"amrState": "idle"},
    )
    mission["events"].append(event["id"])


def pick_sequence(ctx: SimContext, stops: list) -> list:
    """A mission's stops in the order of the module's pick loop: up the first aisle, down the
    next, up the one after, every robot the same way.

    One order over every bay is what keeps robots from blocking each other for good: a robot
    holding a bay only ever waits for one further along, so whoever holds the furthest can
    always go on. A route ordered robot by robot (`routing.Serpentine` alternates by the aisles
    each route happens to visit) sent two robots down one aisle in opposite directions, each
    parked at the bay the other wanted. A robot joins the loop wherever its first free bay is
    and passes over a bay that is taken for another of its bays that is free (`_mission`). A
    bay behind it in this order it takes only if the bay is free at that instant; otherwise it
    waits for it at home, holding nothing.
    """
    walkways = fac_mod.amr_pick_walkways()

    def place(stop):
        loc = ctx.fac.locations[stop.loc_id]
        side = "E" if loc.pos[0] > fac_mod.rack_block_x(loc.aisle) else "W"
        k = walkways.index(loc.aisle if side == "W" else loc.aisle + 1)
        along = loc.pos[2] if k % 2 == 0 else -loc.pos[2]
        return (k, round(along, 2), side, fac_mod.amr_bay(stop.loc_id), stop.loc_id)

    return sorted(stops, key=place)


def _sorter(ctx: SimContext, order) -> tuple[int, dict, "PackStation"]:
    """The sort lane for an order's carton, its index, and the pallets at its end.

    A destination's cartons share a lane: the first carton for a destination opens the free
    destination lane nearest the dock, and the lane stays its own for the day. A destination
    that finds every lane taken goes to the overflow lane. In this building a destination is a
    carrier, which is what its trailers load by. Each lane's end keeps one part-built pallet
    per destination, as a pack station's build does (`_lane_end_class`).
    """
    if not hasattr(ctx, "_amr_lanes"):
        lane_end = _lane_end_class()
        ends = [
            (k, lane, lane_end(
                loc_id=fac_mod.amr_sort_stand_id(k), queue_ids=[], packer="", free_at=0,
                build_loc=fac_mod.amr_sort_pallet_id(k, 0), induct_loc=fac_mod.amr_sort_stand_id(k),
                spots=tuple(fac_mod.amr_sort_pallet_id(k, j) for j in range(len(lane["pallets"]))),
            ))
            for k, lane in enumerate(fac_mod.amr_sort_lanes())
        ]
        if ctx.trucks is not None:
            # A day of scheduled trucks builds each lane's pallets by truck (`flows/trucks.py`).
            from flows.trucks import LanePallets

            for _, _, end in ends:
                end.by_truck = LanePallets(ctx, end)
        ctx._amr_lanes = {
            "free": [end for end in ends if end[1]["kind"] == "destination"],
            "overflow": next(end for end in ends if end[1]["kind"] == "overflow"),
            "of": {},
        }
    lanes = ctx._amr_lanes
    carrier = ctx.master.carrier_of_order[order.id]
    if carrier not in lanes["of"]:
        lanes["of"][carrier] = lanes["free"].pop(0) if lanes["free"] else lanes["overflow"]
    return lanes["of"][carrier]


def _lane_end_class():
    from flows.outbound import PackStation

    @dataclass
    class LaneEnd(PackStation):
        """A sort lane's end. Its palletizer builds each new pallet on the spot either side of
        the lane in turn, so the next one starts while the last waits for its jack."""

        spots: tuple = ()

        def slot_for(self, carrier: str, at: int, litres: float, kg: float, timeout_ms: int):
            group = self.builds.get(carrier, (None, 0, 0, ""))[1]
            if self.rolls(carrier, at, litres, kg, timeout_ms):
                group += 1
            self.build_loc = self.spots[group % len(self.spots)]
            return super().slot_for(carrier, at, litres, kg, timeout_ms)

    return LaneEnd


#: How far a carton rides above the belt's surface. The app stands a carton on its base, so
#: just proud of the belt and of a lane's rollers.
CARTON_RIDE = 0.02


#: Where a carton waits beside a robot it came off, as the app sets it down (`flows/amr.ts`).
CARTON_OFF_Y = 0.6


def belt_ride(station: str, lane: dict, ctx: SimContext) -> list[list[float]]:
    """A carton's way from beside the robot at a station to its sort lane, as a motion path:
    onto the belt's first run in front of the associate, along every run of the belt in turn,
    up and over the main aisle and down onto the sorter, which is its last run, to where the
    sorter diverts it into its lane (`lane_roll` takes it on down)."""
    sx, _, sz = ctx.fac.locations[station].pos
    belt = fac_mod.amr_belt_path()
    (_, zb, top), (_, zs, sort_top) = belt[0], belt[-1]
    points = [(sx, zb, top), *belt[1:-1], (lane["x"], zs, sort_top)]
    return [[round(sx, 3), CARTON_OFF_Y, round(sz, 3)]] + [
        [round(x, 3), round(h + CARTON_RIDE, 3), round(z, 3)] for x, z, h in points
    ]


#: Cartons queue down a sort lane this far apart, and roll down its gravity rollers this fast.
LANE_PITCH = 0.55
LANE_SPEED = 0.6


def lane_roll(lane: dict, place: float) -> list[list[float]]:
    """A carton's roll from the sorter, where it is diverted, down its lane to ``place`` (a z on
    the lane), as a motion path at the lane's falling height."""
    belt = fac_mod.amr_belt_path()
    _, zs, sort_top = belt[-1]
    run = lane["top"] - lane["end"]

    def height(z: float) -> float:
        return sort_top - fac_mod.AMR_SORT_LANE_DROP * (lane["top"] - z) / run

    x = lane["x"]
    return [
        [round(x, 3), round(sort_top + CARTON_RIDE, 3), round(zs, 3)],
        [round(x, 3), round(sort_top + CARTON_RIDE, 3), round(lane["top"], 3)],
        [round(x, 3), round(height(place) + CARTON_RIDE, 3), round(place, 3)],
    ]


def _lane_place(ctx: SimContext, k: int, lane: dict) -> tuple[list[bool], int, float]:
    """The free place nearest the end of lane ``k`` for a carton arriving now: the lane's
    places, the index taken, and its z. A carton stays where it stops until it is lifted, as a
    tote waits in a pack queue: the lane would be full before anything waited off its end."""
    lanes = getattr(ctx, "_amr_lane_places", None)
    if lanes is None:
        lanes = ctx._amr_lane_places = {}
    places = lanes.setdefault(k, [False] * max(1, int((lane["top"] - lane["end"]) // LANE_PITCH)))
    i = next((j for j, taken in enumerate(places) if not taken), len(places) - 1)
    places[i] = True
    return places, i, lane["end"] + i * LANE_PITCH


def _build(
    ctx: SimContext, *, k: int, lane: dict, pallet, carton: dict, job, units: int, kg: float, arrive: int, palletize,
    litres: float | None = None,
):
    """A carton from the sorter onto its pallet, as a process: it rolls down its lane to the
    free place nearest the end, waits there for the lane's palletizer, and goes onto its
    destination's pallet in their hands. The palletizer's row names the roll, their walk if
    they came from another lane, and the carton onto the pallet. ``kg`` is what is in the
    carton and ``litres`` the cube it takes on a pallet, its box unless given (`pallet.py`)."""
    from flows.outbound import onto_pallet
    from sim import amr_palletizer_post

    env = ctx.env
    if arrive > ctx.now:
        yield env.timeout(arrive - ctx.now)
    places, i, place = _lane_place(ctx, k, lane)
    path = lane_roll(lane, place)
    stand = fac_mod.amr_sort_stand_id(k)
    roll = ctx.log.emit(
        ts=ctx.now,
        type="CONVEY",
        actor_id=carton["lpn"],
        refs={"orderId": job.order.id, "waveId": job.wave_id, "lpn": carton["lpn"]},
        from_loc=stand,
        to_loc=stand,
        dur_ms=int(round(_length(path) / LANE_SPEED * 1000)),
        payload={"path": path, "kind": "CARTON", "service": job.order.service, "qty": units},
    )
    rolled = roll["ts"] + roll["durMs"]
    by_truck = getattr(pallet, "by_truck", None)
    placed = None
    if by_truck is not None:
        # Its truck's pallet and its place on it, waiting on the lane for a spot if both are
        # building other trucks' pallets (a day of scheduled trucks).
        placed, _ = yield from by_truck.claim(
            job.order, pallet_mod.carton_litres() if litres is None else litres, kg
        )
    # A palletizer keeps to their group of lanes. On a day of shifts the lanes are shared out
    # among the palletizers on shift now, and a group's holder on a break leaves it to anyone.
    if ctx.shifts is None:
        post = amr_palletizer_post(k, len(ctx.pool.of_role("PALLETIZER")))
    else:
        post = shifts_mod.LanePost("PALLETIZER", k, amr_palletizer_post)
    person, called, walk_event, walk_ms, there = yield from _person(ctx, "PALLETIZER", stand, zone=post)
    start = max(there, rolled)
    built = onto_pallet(
        ctx, station=pallet, carton=carton["lpn"], order=job.order, wave_id=job.wave_id,
        from_loc=stand, from_point=path[-1], at=start, units=units, kg=kg, litres=litres,
        palletizer=person.id, placed=placed,
    )
    placed = ctx.log.events[-1]
    person.free_at = max(person.free_at, built.at)
    ctx.log.ledger(
        id=f"BLD-{carton['lpn']}",
        type="BUILD",
        status="DONE",
        operator_id=person.id,
        wave_id=job.wave_id,
        sku="",
        qty=units,
        lpn=carton["lpn"],
        from_loc=stand,
        to_loc=pallet.build_loc,
        zone=ctx.zone_of(stand),
        assigned_ts=arrive,
        start_ts=called,
        end_ts=built.at,
        travel_ms=walk_ms,
        handle_ms=built.at - start,
        event_ids=[e["id"] for e in (roll, walk_event, placed) if e is not None],
    )
    # Its place on the lane frees as it is lifted; it is the pallet line's once it is on.
    if start > ctx.now:
        yield env.timeout(start - ctx.now)
    places[i] = False
    if built.at > ctx.now:
        yield env.timeout(built.at - ctx.now)
    if by_truck is not None:
        by_truck.land(built, palletize)
    else:
        palletize.carton(built)


def _length(path: list[list[float]]) -> float:
    return sum(
        ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2) ** 0.5 for a, b in zip(path, path[1:])
    )


def _mission(ctx: SimContext, *, robot: Worker, pack_line, strategy):
    """One robot mission, induct to drop-off, as a process."""
    from flows import restock
    from flows.outbound import _stops_for
    from routing import Stop

    env = ctx.env
    policy = config.active().policy
    bound = ctx.now
    mission = {"id": f"MSN{ctx.next_id('MSN'):06d}", "events": [], "travel": 0, "handle": 0, "start": 1 << 62}
    refs = {"taskId": mission["id"]}

    # 1. To an induct station: the one it stands at, else whichever frees first, nearest first,
    # waiting for one at home. It holds where it stands until it drives off; a stand it stepped
    # aside to would otherwise read free, and another robot be sent onto it.
    if ctx.fac.locations[robot.at].type == "AMR_STATION" and _staffed(ctx, robot.at):
        induct, claim = robot.at, None
    else:
        ctx.hold_point(robot.at, robot.id)
        induct, claim = yield from _claim_any(ctx, _stations(ctx, robot.at), robot=robot, refs=refs, mission=mission)
    while True:
        arrived, work, _, _ = yield from _drive(ctx, robot, induct, 0, refs, mission, claim=claim)
        if arrived > ctx.now:
            yield env.timeout(arrived - ctx.now)
        if not (yield from _closed(ctx, induct)):
            break
        # Its inductor's shift ended as the robot came: on to a station that is open.
        ctx.hold_point(robot.at, robot.id)
        induct, claim = yield from _claim_any(ctx, _stations(ctx, robot.at), robot=robot, refs=refs, mission=mission)

    # 2. The most urgent jobs waiting, as many as the robot carries. With none left, the work it
    # was bound for went out on another robot, and this one is free again where it stands. If it
    # drove here for it, the drive is still its mission's row, with no cartons: unbooked, a robot
    # whose every mission of a day came to nothing worked in the log with no row in the ledger,
    # and the gate refused the day. One that stood at the station already has nothing to book.
    board = _board(ctx)
    ctx._amr_queued -= 1
    if ctx.release is not None and len(board) < policy.amr.containers:
        # A day released by truck: the released work cannot fill this robot, so the next truck
        # is pulled forward if its route has room (`flows/release.py`).
        ctx.release.starved()
    jobs = [heapq.heappop(board) for _ in range(min(policy.amr.containers, len(board)))]
    if not jobs:
        drove = bool(mission["events"])
        _idle(ctx, robot, refs, mission, at=ctx.now, where=induct)
        if drove:
            ctx.log.ledger(
                id=mission["id"],
                type="MISSION",
                status="DONE",
                operator_id=robot.id,
                equipment_id="AMR",
                sku="",
                qty=0,
                from_loc=induct,
                to_loc=induct,
                zone=ctx.zone_of(induct),
                assigned_ts=bound,
                start_ts=min(mission["start"], ctx.now),
                end_ts=ctx.now,
                travel_ms=mission["travel"],
                handle_ms=0,
                event_ids=mission["events"],
            )
        return
    cartons = [
        {"lpn": ctx.lpn("CTN"), "orderId": job.order.id, "slot": i, "service": job.order.service}
        for i, job in enumerate(jobs)
    ]
    wave_refs = {**refs, "waveId": jobs[0].wave_id}
    induct_ms = sum(_uniform_ms(ctx, policy.times.induct_ms, f"induct:{c['lpn']}") for c in cartons)
    while True:
        handed = yield from _handover(
            ctx, robot=robot, point=induct, kind="AMR_INDUCT", ms=induct_ms, cartons=cartons,
            arrived=arrived, work=work, refs=wave_refs, mission=mission,
        )
        if handed is not None:
            break
        # Its inductor went home before they could come: on to a station that is open.
        induct, arrived, work = yield from _move_on(ctx, robot, refs, mission)
    inducted, _, book = handed
    book()
    if inducted > ctx.now:
        yield env.timeout(inducted - ctx.now)

    # 3. The picks, routed through the module and taken a bay at a time: one stop wherever the
    # route visits a bay, however many of its slots the cartons need.
    carton_of: dict[int, int] = {}
    #: Units of its line each stop takes, where a carton holds part of a line (the store book).
    part_qty: dict[int, int] = {}
    stops = []
    for i, job in enumerate(jobs):
        if job.picks is None:
            for stop in _stops_for(ctx, job.lines):
                carton_of[id(stop)] = i
                stops.append(stop)
            continue
        for line, qty, loc_id in job.picks:
            loc = ctx.fac.locations[loc_id]
            stop = Stop(loc_id=loc_id, aisle=loc.aisle, z=loc.pos[2], payload=line)
            carton_of[id(stop)] = i
            part_qty[id(stop)] = qty
            stops.append(stop)
    units = [0] * len(jobs)
    #: What is in each carton as it is picked: (sku, units), for its cube and weight.
    held: list[list] = [[] for _ in jobs]
    runs = [list(run) for _, run in itertools.groupby(pick_sequence(ctx, stops), key=lambda s: fac_mod.amr_bay(s.loc_id))]
    # Its bays one at a time, in the pick loop's order but for a bay that is taken (`_next_bay`).
    cells = policy.amr.cells
    points = [run[0].loc_id for run in runs]
    left, here = list(range(len(runs))), None
    while left:
        here, claim = yield from _next_bay(ctx, robot, points, left, here, refs, mission)
        left.remove(here)
        bay = fac_mod.amr_bay(points[here])
        run = list(runs[here])
        handles = [_pick_ms(ctx, jobs[carton_of[id(s)]], s, part_qty.get(id(s), s.payload.qty)) for s in run]
        point = run[0].loc_id
        _stops(ctx)[robot.id] = bay
        arrived, work, _, queue = yield from _drive(ctx, robot, point, sum(handles), refs, mission, claim=claim)
        if cells and arrived > ctx.now:
            # The cell's associate is called when the robot stands at the bay, not as it sets
            # off: called then, they stood at the stand while it drove up, with other robots
            # in their cell waiting.
            yield env.timeout(arrived - ctx.now)
        stand = fac_mod.amr_pick_stand_id(bay)
        person, called, walk_event, walk_ms, there = yield from _person(
            ctx, "ZONE_PICKER", stand, zone=_post_of(ctx, "ZONE_PICKER", point), look_again=True,
        )
        start = ctx.face_slot(stand, max(arrived, work, there), sum(handles))
        serve = ctx.log.emit(
            ts=start, type="AMR_STATE", actor_id=robot.id, refs=refs, from_loc=point,
            dur_ms=sum(handles), payload={"amrState": "serve", "picker": person.id},
        )
        mission["events"].append(serve["id"])
        mission["handle"] += sum(handles)
        t = start
        for k, (stop, handle) in enumerate(zip(run, handles)):
            line, i = stop.payload, carton_of[id(stop)]
            job, first = jobs[i], k == 0
            want = part_qty.get(id(stop), line.qty)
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
            task, more = f"PCK-{line.id}", {}
            if job.picks is not None:
                # A line split over two cartons confirms in parts, as it does on a cart.
                part = ctx._amr_parts_done.get(line.id, 0)
                ctx._amr_parts_done[line.id] = part + 1
                if part:
                    task = f"PCK-{line.id}.{part}"
                if exception and restock.on():
                    # On a day of cycle stock, why the slot was short.
                    more["cause"] = restock.short_cause(ctx, line.sku, stop.loc_id, confirm)
                if part + 1 < ctx._amr_parts_left[line.id]:
                    more["part"] = True
            confirm_event = ctx.log.emit(
                ts=confirm,
                type="PICK_CONFIRM",
                actor_id=person.id,
                refs={
                    "orderId": job.order.id,
                    "orderLineId": line.id,
                    "waveId": job.wave_id,
                    "sku": line.sku,
                    "lpn": cartons[i]["lpn"],
                    "taskId": task,
                },
                from_loc=stop.loc_id,
                payload={
                    "qty": qty,
                    "pickType": "EACH",
                    "service": job.order.service,
                    "robot": robot.id,
                    "slot": i,
                    # Which of the module's zones this pick is in, counted from 1, for the
                    # associate's card in the app.
                    "zone": fac_mod.amr_zone_of(ctx.fac.locations[point]) + 1,
                    "travelMs": walk_ms if first else 0,
                    "handleMs": handle,
                    # Per stop, never cumulative (see `_walk_tour`): the first pick at a bay
                    # carries the stop's waits, the rest none.
                    "queueMs": queue if first else 0,
                    "waitMs": 0,
                    # The two waits collaborative picking trades against each other: the robot
                    # at the bay waiting for its person, and the person waiting for the robot.
                    "robotWaitMs": max(0, start - max(arrived, work)) if first else 0,
                    "pickerWaitMs": max(0, start - there) if first else 0,
                    "exception": exception,
                    **more,
                },
            )
            ctx.log.ledger(
                id=task,
                type="PICK",
                status="SHORT" if exception else "DONE",
                operator_id=person.id,
                equipment_id="AMR",
                wave_id=job.wave_id,
                sku=line.sku,
                qty=qty,
                order_line_id=line.id,
                lpn=cartons[i]["lpn"],
                from_loc=stop.loc_id,
                to_loc=cartons[i]["lpn"],
                zone=ctx.zone_of(stop.loc_id),
                assigned_ts=called,
                start_ts=t,
                end_ts=confirm,
                travel_ms=walk_ms if first else 0,
                handle_ms=handle,
                pick_type="EACH",
                exception=exception,
                event_ids=[e["id"] for e in ((walk_event if first else None), confirm_event) if e is not None],
            )
            t = confirm
        person.free_at = max(person.free_at, t)
        robot.free_at = max(robot.free_at, t)
        # The bay's booking runs to the last pick, however late the person came.
        ctx.face_slot(point, t, 0)
        if t > ctx.now:
            yield env.timeout(t - ctx.now)
        del _stops(ctx)[robot.id]

    if ctx.trucks is not None:
        # A carton set aside empty will not go on its truck.
        for i, job in enumerate(jobs):
            if units[i] <= 0:
                ctx.trucks.set_aside(job.order.id)

    # 4. Drop-off at a station: a free one, nearest first; or a place in the shortest queue, down
    # which the robot moves up to its station; or, with every queue full, whichever station frees
    # first, waited for at its last bay. It stays at the station after: the station's associate
    # loads its next cartons too, if the board has any (step 1).
    while True:
        station, claim = yield from _station_for(ctx, robot, refs, mission)
        if not (yield from _closed(ctx, station)):
            break
        # Its inductor's shift ended while the robot waited for it: on to a station that is open.
        _points(ctx)[0][station].release(claim)
    unload_ms = sum(_uniform_ms(ctx, policy.times.unload_ms, f"unload:{c['lpn']}") for c in cartons)
    station, handed = yield from _drop_off(
        ctx, robot=robot, station=station, claim=claim, unload_ms=unload_ms, cartons=cartons,
        refs=refs, wave_refs=wave_refs, mission=mission,
    )
    unloaded, associate, book = handed

    # 5. Each carton comes off closed and goes onto the belt in one motion (CARTONIZE), rides it
    # over the main aisle to the sorter (CONVEY), and leaves it at its destination's lane, down
    # which it rolls to the palletizer and onto that destination's pallet (`_build`). From there
    # the pallet line takes it to staging and the trailer. A carton every line of which came up
    # short has nothing in it to ship, and is set aside.
    speed = policy.physics.conveyor_speed
    each = unload_ms // len(cartons)
    handled: list[str] = []
    closes: list[str] = []
    landed = unloaded
    for i, (carton, job) in enumerate(zip(cartons, jobs)):
        if units[i] == 0:
            continue
        off = unloaded - unload_ms + each * (i + 1)
        closed = ctx.log.emit(
            ts=off,
            type="CARTONIZE",
            actor_id=associate.id,
            refs={"orderId": job.order.id, "waveId": job.wave_id, "lpn": carton["lpn"]},
            to_loc=station,
            payload={
                "cartonId": carton["lpn"],
                "cartonDims": pallet_mod.CARTON_DIMS,
                "kind": "CARTON",
                "service": job.order.service,
                "qty": units[i],
            },
        )
        k, lane, pallet = _sorter(ctx, job.order)
        path = belt_ride(station, lane, ctx)
        ride_ms = int(round(_length(path) / speed * 1000))
        ride = ctx.log.emit(
            ts=off,
            type="CONVEY",
            actor_id=carton["lpn"],
            refs={"orderId": job.order.id, "waveId": job.wave_id, "lpn": carton["lpn"]},
            from_loc=station,
            to_loc=pallet.loc_id,
            dur_ms=ride_ms,
            payload={"path": path, "kind": "CARTON", "service": job.order.service, "qty": units[i]},
        )
        handled += [closed["id"], ride["id"]]
        closes.append(closed["id"])
        litres, kg = pallet_mod.contents(ctx.master.skus, held[i])
        ctx.tasks.append(env.process(_build(
            ctx, k=k, lane=lane, pallet=pallet, carton=carton, job=job, units=units[i],
            kg=kg, litres=pallet_mod.carton_cube(litres),
            arrive=off + ride_ms, palletize=pack_line.palletize,
        )))
        landed = max(landed, off + ride_ms)
    # The associate is done when the last carton is on the belt; the row runs until the last
    # reaches its lane, so it covers every event it names. The palletizer's row takes it from
    # there.
    associate.free_at = max(associate.free_at, unloaded)
    if ctx.shifts is None:
        book(handled, until=landed)
    else:
        # On a day of shifts the row ends with the associate's own work, so a break taken as the
        # last carton goes onto the belt lies outside it. The belt rides are no one's work, as
        # they are from a cart or a goods-to-person station.
        book(closes)

    if unloaded > ctx.now:
        yield env.timeout(unloaded - ctx.now)
    robot.free_at = max(robot.free_at, unloaded)
    _idle(ctx, robot, refs, mission, at=unloaded, where=station)
    ctx.log.ledger(
        id=mission["id"],
        type="MISSION",
        status="DONE",
        operator_id=robot.id,
        equipment_id="AMR",
        wave_id=jobs[0].wave_id,
        sku="",
        qty=sum(units),
        lpn=cartons[0]["lpn"],
        from_loc=induct,
        to_loc=station,
        zone=ctx.zone_of(station),
        assigned_ts=bound,
        start_ts=min(mission["start"], unloaded),
        end_ts=unloaded,
        travel_ms=mission["travel"],
        handle_ms=mission["handle"],
        event_ids=mission["events"],
    )
    if ctx.release is not None and ctx._amr_queued == 0:
        # The robot frees with no mission queued for it: the next truck is pulled forward.
        ctx.release.starved()
