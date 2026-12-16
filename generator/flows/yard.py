"""Yard — trailer lifecycle from gate to door to departure, plus outbound loading.

Owns both door groups. Whether a trailer is inbound or outbound is a property of the
trailer record, not of a separate flow, so one module runs the whole gate -> yard slot ->
door -> depart cycle for either direction.

Door occupancy is held by trailer id and released on departure, which is what lets the
app's reducer keep `doorOccupied` honest without a scheduler.
"""

from __future__ import annotations

import math

import simpy

import facility as fac_mod
from demand import Load, Trailer
import config


def YARD_MANOEUVRE_SPEED() -> float:
    return config.active().policy.physics.yard_manoeuvre_speed


def YARD_ROAD_SPEED() -> float:
    return config.active().policy.physics.yard_road_speed
from routing import bezier, polyline_3d, round_corners, travel_ms
from sim import Move, SimContext

#: Time a trailer waits in the yard between checking in and being called to a door.
YARD_DWELL_MS = (4 * 60_000, 16 * 60_000)
#: Manoeuvring time to back onto a door. Over the ~27 m backing curve this is about
#: 0.45 m/s — slow, as backing a 16 m rig onto a door is, but no longer the twelve-fold
#: drop from the approach leg that made docking read as two unrelated animations spliced
#: together.
SPOT_MS = 60_000

#: Manoeuvring time to reverse into a parking bay. Shorter than a dock: no wall to judge.
BAY_SPOT_MS = 35_000

#: Time to pull off a door and square up on the yard road before driving out.
PULL_OFF_MS = 25_000

def _LOAD_PICKUP_MS() -> int:
    """Getting the forks under a staged pallet."""
    return config.active().policy.times.load_pickup_ms

#: Corner radius for yard-road turns. A tractor and trailer needs about 11 m; at 8 m the
#: rig was cutting 53-degree corners inside 3.5 m, which is a radius of under four.
YARD_CORNER_R = 13.0


class Site:
    """The yard's shared ground as resources on the clock.

    The road — gate lane, through road, dock frontage — is one resource. Every rig movement
    in the yard crosses it, and a 16 m rig reversing into a bay or onto a door stands across
    it while it does. Planned alone, rigs drove through each other there (23 overlaps a day),
    so a manoeuvre holds the road for the whole of it, and a rig that has to wait does so off
    the road: outside the gate, in its bay, or on its door. Holding it also keeps a
    neighbour's backing arc clear, which a separate swing rule used to do.

    A door holds one trailer from the moment it is called off its bay until it has pulled
    off; a bay holds one parked rig. These replace the scalar door, swing and bay maps and
    the interval bookings on the road, all of which let a trailer planned later in the code
    take a door or a gap earlier in time.
    """

    # The yard road carries one rig at a time.

    def __init__(self, ctx: SimContext) -> None:
        env = ctx.env
        self.road = simpy.Resource(env, capacity=1)
        self.doors = {
            loc.id: simpy.Resource(env, capacity=1)
            for loc in ctx.fac.locations.values()
            if loc.type in ("DOCK_IN", "DOCK_OUT")
        }
        bays = sorted(
            loc.id
            for loc in ctx.fac.locations.values()
            if loc.type == "YARD_SLOT" and loc.id.startswith("Y-")
        )
        self._bays = simpy.Resource(env, capacity=len(bays))
        self._free_bays = bays
        #: Trailers booked to each door and not yet gone — what a dispatcher choosing a
        #: door can see, including rigs still on their way to it.
        self.booked: dict[str, int] = {}

    def busy(self, door_id: str) -> int:
        return self.booked.get(door_id, 0)


def visit(
    ctx: SimContext,
    site: Site,
    *,
    trailer: Trailer,
    door_id: str,
    doors: list[str],
    work,
    settle_ms: int,
    called_at: int | None = None,
    on_depart=None,
):
    """A trailer's time on site, as a process: gate, bay, door, work, pull off.

    ``work(docked_at)`` is the unload or the load, itself a process step, returning when
    the last unit is done; the rig pulls off ``settle_ms`` after it. ``doors`` is the door
    line this one sits in, for the neighbour check on which side to set up. A scheduled
    trailer is called to its door at ``called_at`` and waits in its bay until then, where any
    other waits its yard dwell. ``on_depart()``, when given, says what the pull-off carries
    besides the rig's own motion.
    """
    env = ctx.env
    site.booked[door_id] = site.booked.get(door_id, 0) + 1
    if trailer.appointment > env.now:
        yield env.timeout(trailer.appointment - env.now)

    # A bay, then the road: a rig that finds either busy waits outside the gate.
    bay_turn = site._bays.request()
    yield bay_turn
    slot_id = site._free_bays.pop(0)
    with site.road.request() as road:
        yield road
        yield env.timeout(_park(ctx, trailer=trailer, slot_id=slot_id))

    if called_at is None:
        yield env.timeout(int(ctx.draw(f"dwell:{trailer.id}").uniform(*YARD_DWELL_MS)))
    elif called_at > env.now:
        yield env.timeout(called_at - env.now)

    # Called to the door once it is free, in service, and the road is clear for the drive
    # and the reverse. The outage is asked at the moment the trailer wants the door: with
    # every door declared out from 11:00 to 12:30, ten trailers used to dock anyway,
    # because the check was made when the door last became free.
    door_turn = site.doors[door_id].request()
    yield door_turn
    while True:
        blocked = ctx.disruptions.door_blocked_until(door_id, ctx.now)
        if blocked > ctx.now:
            yield env.timeout(blocked - ctx.now)
            continue
        road = site.road.request()
        yield road
        if ctx.disruptions.door_blocked_until(door_id, ctx.now) > ctx.now:
            site.road.release(road)
            continue
        break
    side = _clear_approach_side(ctx, site, door_id, doors, ctx.fac.locations[slot_id].pos[0])
    manoeuvre = _dock(ctx, trailer=trailer, slot_id=slot_id, door_id=door_id, side=side)
    # The bay is free the moment the rig pulls off it for its door.
    site._free_bays.append(slot_id)
    site._free_bays.sort()
    site._bays.release(bay_turn)
    yield env.timeout(manoeuvre)
    site.road.release(road)

    done = yield from work(ctx.now)
    if done + settle_ms > ctx.now:
        yield env.timeout(done + settle_ms - ctx.now)

    with site.road.request() as road:
        yield road
        pull_off, to_gate = _depart(ctx, trailer=trailer, door_id=door_id, extra=on_depart() if on_depart else None)
        yield env.timeout(pull_off)
        site.doors[door_id].release(door_turn)
        yield env.timeout(to_gate)
    site.booked[door_id] -= 1


def _clear_approach_side(
    ctx: SimContext, site: Site, door_id: str, doors: list[str], slot_x: float
) -> str | None:
    """Which side to set up on, given what is parked next door.

    The arc sweeps about a door's width, so backing in from a side whose neighbour is
    occupied drives through them. Prefer the side the trailer is coming from; take the
    other if that neighbour is busy and this one is not.
    """
    index = doors.index(door_id)
    door_x = ctx.fac.locations[door_id].pos[0]
    preferred = "E" if slot_x <= door_x else "W"

    def busy(offset: int) -> bool:
        neighbour = index + offset
        return 0 <= neighbour < len(doors) and site.doors[doors[neighbour]].count > 0

    east_busy, west_busy = busy(1), busy(-1)
    if preferred == "E" and east_busy and not west_busy:
        return "W"
    if preferred == "W" and west_busy and not east_busy:
        return "E"
    return preferred


def _park(ctx: SimContext, *, trailer: Trailer, slot_id: str) -> int:
    """Gate -> yard bay, from now. Returns how long the manoeuvre takes."""

    # Parking is the same two-manoeuvre shape as docking: drive past the bay to a set-up
    # point on the road, then reverse in. The rig therefore rests nose-out, which is both
    # how a trailer park actually looks and what removes the standing 177-degree pivot it
    # used to perform when called to a door.
    slot_x = ctx.fac.locations[slot_id].pos[0]
    gate_x = ctx.fac.locations["GATE"].pos[0]
    bay_side = "W" if slot_x <= gate_x else "E"
    bay_approach = fac_mod.bay_approach_id(slot_id, bay_side)

    to_approach = ctx.move("GATE", bay_approach, YARD_ROAD_SPEED(), corner_r=0.0)
    to_approach.path = polyline_3d(
        round_corners([(p[0], p[2]) for p in to_approach.path], radius=YARD_CORNER_R), 0.0
    )
    at = ctx.now
    ctx.log.emit(
        ts=at,
        type="TRUCK_ARRIVE_GATE",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc="GATE",
        to_loc=bay_approach,
        dur_ms=to_approach.dur_ms,
        payload={
            "path": to_approach.path,
            "kind": "TRUCK",
            "carrier": trailer.carrier,
            "direction": trailer.direction,
            "reversing": False,
        },
    )
    at_bay_approach = at + to_approach.dur_ms

    ctx.log.emit(
        ts=at_bay_approach,
        type="TRUCK_ARRIVE_GATE",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc=bay_approach,
        to_loc=slot_id,
        dur_ms=BAY_SPOT_MS,
        payload={
            "path": _reverse_into(ctx, bay_approach, slot_id, _tangent_at_end(to_approach.path)),
            "kind": "TRUCK",
            "carrier": trailer.carrier,
            "direction": trailer.direction,
            "reversing": True,
        },
    )
    return to_approach.dur_ms + BAY_SPOT_MS


def _dock(ctx: SimContext, *, trailer: Trailer, slot_id: str, door_id: str, side: str | None) -> int:
    """Yard bay -> door, from now. Returns how long the manoeuvre takes.

    ``side`` forces which side the trailer sets up on; without it the side follows the
    direction it came from.
    """
    slot_x = ctx.fac.locations[slot_id].pos[0]
    # Docking is two manoeuvres, because that is how a trailer gets onto a door: drive
    # forward past it to a set-up point, then reverse back on a curve. Which side that
    # set-up point is on depends on which way the trailer came — a driver passes the door
    # and reverses back, so the set-up point is beyond it in the direction of travel.
    door_x = ctx.fac.locations[door_id].pos[0]
    side = side or ("E" if slot_x <= door_x else "W")
    approach_loc = fac_mod.approach_id(door_id, side)

    # The drive to the set-up point must arrive along the frontage lane, having already
    # passed the door — that is what makes the manoeuvre a simple two-point turn. Routing
    # straight to the point let the graph dogleg up the door's own spur at the last moment
    # (west, then north, then west again), which on screen was the rig pivoting 90 degrees
    # and back right before the reverse began. So the route runs to a junction on the
    # *near* side of the door, and the sweep up onto the lane and past the door is stated
    # explicitly; one rounded S, ending parallel to the wall.
    apx, _, apz = ctx.fac.locations[approach_loc].pos
    slot_pos = ctx.fac.locations[slot_id].pos
    join = fac_mod.road_id(door_id, "W" if side == "E" else "E")
    jx, _, _ = ctx.fac.locations[join].pos
    if (slot_pos[0] - jx) * (1.0 if side == "E" else -1.0) > 0 and abs(slot_pos[0] - apx) >= 9.0:
        # The bay already faces the door line at or past the join: routing via the join
        # meant driving away from the door and swinging back — on screen a 90-degree turn
        # and a 180 before the reverse even began. A rig parked opposite its door just
        # drives straight ahead to the set-up point and backs in — provided the lane gives it
        # a corner's worth of run. A bay almost square to its door (Y-16 onto DO-07, 6.5 m)
        # left a 9 m corner no room: the rig pivoted onto the lane and swung its cab across
        # the trailer on the next door. Those take the join like everyone else.
        sweep = round_corners(
            [(slot_pos[0], slot_pos[2]), (slot_pos[0], apz), (apx, apz)], radius=9.0
        )
    else:
        leg = ctx.move(slot_id, join, YARD_MANOEUVRE_SPEED(), corner_r=0.0)
        sweep = round_corners(
            [(p[0], p[2]) for p in leg.path] + [(jx, apz), (apx, apz)], radius=9.0
        )
    metres = sum(
        math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(sweep, sweep[1:])
    )
    to_door_approach = Move(
        path=polyline_3d(sweep, 0.0),
        dur_ms=travel_ms(sweep, YARD_MANOEUVRE_SPEED()),
        metres=metres,
    )
    assign_at = ctx.now
    ctx.log.emit(
        ts=assign_at,
        type="DOCK_ASSIGN",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        to_loc=door_id,
        payload={"doorId": door_id, "carrier": trailer.carrier},
    )
    ctx.log.emit(
        ts=assign_at,
        type="TRUCK_DOCK",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc=slot_id,
        to_loc=approach_loc,
        dur_ms=to_door_approach.dur_ms,
        payload={
            "path": to_door_approach.path,
            "kind": "TRUCK",
            "doorId": door_id,
            "carrier": trailer.carrier,
            "reversing": False,
        },
    )
    at_approach = assign_at + to_door_approach.dur_ms

    ctx.log.emit(
        ts=at_approach,
        type="TRUCK_DOCK",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc=approach_loc,
        to_loc=door_id,
        dur_ms=SPOT_MS,
        payload={
            "path": _reverse_curve(
                ctx, approach_loc, door_id, _tangent_at_end(to_door_approach.path)
            ),
            "kind": "TRUCK",
            "doorId": door_id,
            "carrier": trailer.carrier,
            "reversing": True,
        },
    )
    return to_door_approach.dur_ms + SPOT_MS


def _unit(ax: float, az: float, bx: float, bz: float) -> tuple[float, float]:
    dx, dz = bx - ax, bz - az
    length = math.hypot(dx, dz)
    return (0.0, 1.0) if length < 1e-9 else (dx / length, dz / length)


def _tangent_at_end(path: list[list[float]]) -> tuple[float, float]:
    """Direction of travel over a path's final segment."""
    if len(path) < 2:
        return (0.0, 1.0)
    a, b = path[-2], path[-1]
    return _unit(a[0], a[2], b[0], b[2])


def _reverse_arc(
    frm: tuple[float, float], to: tuple[float, float], arrival: tuple[float, float], tail: float
) -> list[list[float]]:
    """The backing arc from a set-up point onto a target, entered square.

    The first control point is placed *behind* the way the rig arrived, so the curve starts
    by reversing back along its own line. That is what a driver does, and it is also what
    keeps the picture continuous: facing while reversing is the opposite of the direction
    of travel, so if the reverse did not begin along the arrival line the trailer would
    snap round the instant the gear changed — a visible flick before every manoeuvre.

    The last few metres run straight, which fixes the resting heading square-on instead of
    a few degrees askew. Both the dock and the parking bay are entered along z, from
    opposite directions, so the tail follows the sign of the approach rather than assuming
    one of them.
    """
    ax, az = frm
    dx, dz = to
    entry = 1.0 if dz >= az else -1.0
    straight_from = dz - entry * tail

    # Back straight for a couple of metres before cutting the wheel. A bezier that starts
    # turning immediately has its highest curvature exactly where the rig is slowest, so
    # it read as a flick at the gear change: 62 degrees inside 0.2 m.
    setback = 2.5
    bx, bz = ax - arrival[0] * setback, az - arrival[1] * setback
    lead = [(ax + (bx - ax) * i / 2, az + (bz - az) * i / 2) for i in range(0, 2)]

    curve = bezier(
        (bx, bz),
        (bx - arrival[0] * 6.0, bz - arrival[1] * 6.0),
        (dx, straight_from - entry * 4.0),
        (dx, straight_from),
    )
    run = [(dx, straight_from + (dz - straight_from) * i / 3) for i in range(1, 4)]
    return polyline_3d(lead + curve + run, 0.0)


def _reverse_curve(
    ctx: SimContext, approach_loc: str, door_id: str, arrival: tuple[float, float]
) -> list[list[float]]:
    """Backing onto a dock door."""
    ax, _, az = ctx.fac.locations[approach_loc].pos
    dx, _, dz = ctx.fac.locations[door_id].pos
    return _reverse_arc((ax, az), (dx, dz), arrival, 3.0)


def _reverse_into(
    ctx: SimContext, approach_loc: str, slot_id: str, arrival: tuple[float, float]
) -> list[list[float]]:
    """Backing into a parking bay off the yard road."""
    ax, _, az = ctx.fac.locations[approach_loc].pos
    sx, _, sz = ctx.fac.locations[slot_id].pos
    return _reverse_arc((ax, az), (sx, sz), arrival, 3.0)


def _depart(ctx: SimContext, *, trailer: Trailer, door_id: str, extra: dict | None = None) -> tuple[int, int]:
    """Pull off the door and leave through the gate — forwards, in two legs.

    Two legs because they are two different speeds. Squaring a 16 m rig off a dock is
    manoeuvring; the run to the gate is driving. Timing both as one move meant the whole
    83 m departure ran at 0.7 m/s — the truck crawled off the site — because the spotting
    allowance was being added to the drive rather than spent on the manoeuvre.

    Neither leg goes back via the dock set-up point. That sits to one side of the door, so
    routing through it sent the rig the wrong way up the yard and then through a
    180-degree turn to come back, which on screen was a hard flick to the right.

    Emitted from now. Returns (pull-off, drive to the gate) durations; a rig that found the
    road busy waited on its door, which it still held.
    """
    dx, _, dz = ctx.fac.locations[door_id].pos
    gate_x = ctx.fac.locations["GATE"].pos[0]
    side = "W" if dx > gate_x else "E"
    road = fac_mod.road_id(door_id, side)
    rx, _, rz = ctx.fac.locations[road].pos

    # Straight out square to the wall, then round the corner onto the road so the leg ends
    # already pointing at the gate. The junction is offset for exactly this reason.
    pull_off = polyline_3d(round_corners([(dx, dz), (dx, rz), (rx, rz)], radius=9.0), 0.0)
    to_gate = ctx.move(road, "GATE", YARD_ROAD_SPEED(), corner_r=0.0)
    at = ctx.now
    ctx.log.emit(
        ts=at,
        type="TRUCK_DEPART",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc=door_id,
        to_loc=road,
        dur_ms=PULL_OFF_MS,
        payload={
            "path": pull_off,
            "kind": "TRUCK",
            "doorId": door_id,
            "carrier": trailer.carrier,
            "reversing": False,
            # A scheduled truck's pull-off says which truck it is and how it left (the study's
            # new day). Only this leg: the drive to the gate is the same departure.
            **(extra or {}),
        },
    )
    on_road = at + PULL_OFF_MS

    ctx.log.emit(
        ts=on_road,
        type="TRUCK_DEPART",
        actor_id=trailer.id,
        refs={"trailerId": trailer.id, "loadId": trailer.load_id, "asnId": trailer.asn_id},
        from_loc=road,
        to_loc="GATE",
        dur_ms=to_gate.dur_ms,
        payload={
            "path": polyline_3d(
                round_corners([(p[0], p[2]) for p in to_gate.path], radius=YARD_CORNER_R), 0.0
            ),
            "kind": "TRUCK",
            "doorId": door_id,
            "carrier": trailer.carrier,
            "reversing": False,
            # Only the last leg takes the rig off site. Without this the trailer vanished
            # the moment it reached the road.
            "leaving": True,
        },
    )
    return PULL_OFF_MS, to_gate.dur_ms


def load_one(
    ctx: SimContext,
    *,
    loader,
    load: Load,
    trailer: Trailer,
    door_id: str,
    unit,
    yard=None,
    first: bool = False,
    start_extra: dict | None = None,
):
    """One unit load onto the trailer at its door: fetch, haul, stow, scan (a process step).

    Every unit load is scanned onto the truck individually, so the manifest the TMS
    reports is literally the set of things that moved — a truck's manifest equals the
    loads at its door. The trailer's first unit carries the
    ``LOAD_START``, the same way a receiver's walk to the door belongs to the first pallet
    they break off. Returns when the unit is stowed.
    """
    pending_events = []
    if first:
        pending_events.append(ctx.log.emit(
            ts=ctx.now,
            type="LOAD_START",
            actor_id=loader.id,
            refs={"loadId": load.id, "trailerId": trailer.id},
            # A scheduled truck's load names the truck and when it is due to leave.
            payload={"doorId": door_id, "carrier": load.carrier, **(start_extra or {})},
        )["id"])
    pending_assigned = ctx.now
    shipped_orders: set[str] = set()

    # The unit is staged before the loader is sent for it, so the loader leaves now.
    fetch = yield from ctx.go(lambda t: ctx.travel(loader, unit.loc_id, at=t))
    depart = fetch.start
    fetch_event = ctx.log.emit(
        ts=depart,
        type="LOAD_SCAN",
        actor_id=loader.id,
        refs={"loadId": load.id, "trailerId": trailer.id, "lpn": unit.actor_id},
        from_loc=loader.at,
        to_loc=unit.loc_id,
        dur_ms=fetch.dur_ms,
        payload={**fetch.motion, "doorId": door_id, "equipment": loader.equipment, "phase": "fetch"},
    )
    at_lane = max(depart + fetch.dur_ms, unit.ready_at)
    loader.at = unit.loc_id
    pickup = _LOAD_PICKUP_MS()
    loader.free_at = at_lane + pickup
    yield ctx.env.timeout(at_lane + pickup - ctx.now)
    haul = yield from ctx.go(lambda t: ctx.move(unit.loc_id, door_id, loader.speed, at=t, who=loader))
    lifted = haul.start
    # The lane frees the moment the forks take the pallet — fed back to staging so a
    # lane is only ever reassigned after its freight has actually left it.
    if yard is not None:
        yard.release(unit.loc_id, lifted)
    # Two actors travel, so two events — the pattern every carried haul uses.
    haul_events = []
    for actor_id, extra in (
        (loader.id, {"equipment": loader.equipment, "phase": "haul"}),
        (unit.actor_id, {"kind": unit.kind, "service": unit.service,
                         "cartonId": unit.actor_id if unit.kind == "CARTON" else None}),
    ):
        haul_events.append(ctx.log.emit(
            ts=lifted,
            type="LOAD_SCAN",
            actor_id=actor_id,
            refs={
                "loadId": load.id,
                "trailerId": trailer.id,
                "orderId": unit.order_id,
                "lpn": unit.actor_id,
            },
            from_loc=unit.loc_id,
            to_loc=door_id,
            dur_ms=haul.dur_ms,
            payload={**haul.motion, "doorId": door_id, **extra},
        ))
    loader.at = door_id
    stow = ctx.load_ms(f"load:{unit.actor_id}")
    now = lifted + haul.dur_ms + stow
    loader.free_at = now

    # One task per unit load put aboard. Fetch out, haul back, stow: the loader's
    # whole cycle, which used to be the largest block of worked time in the building
    # that no labour row accounted for.
    ctx.log.ledger(
        id=f"LOD-{unit.actor_id}",
        type="LOAD",
        status="DONE",
        operator_id=loader.id,
        equipment_id=loader.equipment,
        sku="-",
        qty=unit.qty,
        lpn=unit.actor_id,
        from_loc=unit.loc_id,
        to_loc=door_id,
        zone=ctx.zone_of(door_id),
        assigned_ts=pending_assigned if pending_events else depart,
        start_ts=depart,
        end_ts=now,
        travel_ms=fetch.dur_ms + haul.dur_ms,
        handle_ms=pickup + stow,
        event_ids=pending_events + [fetch_event["id"]] + [e["id"] for e in haul_events],
    )
    pending_events = []
    pending_assigned = now

    if unit.manifest:
        # A wrapped pallet ships everything aboard: one confirm per carton, so every
        # order it carries is confirmed — the pallet used to ship under only its
        # last carton's order and quietly under-report the rest.
        for carton_id, order_id, qty, service in unit.manifest:
            ctx.log.emit(
                ts=now,
                type="SHIP_CONFIRM",
                actor_id=carton_id,
                refs={
                    "loadId": load.id,
                    "trailerId": trailer.id,
                    "orderId": order_id,
                    "lpn": carton_id,
                },
                from_loc=door_id,
                payload={
                    "cartonId": carton_id,
                    "kind": "CARTON",
                    "service": service,
                    "qty": qty,
                    "doorId": door_id,
                    "parentLpn": unit.actor_id,
                },
            )
            shipped_orders.add(order_id)
    ctx.log.emit(
        ts=now,
        type="SHIP_CONFIRM",
        actor_id=unit.actor_id,
        refs={
            "loadId": load.id,
            "trailerId": trailer.id,
            "orderId": unit.order_id,
            "lpn": unit.actor_id,
        },
        from_loc=door_id,
        payload={
            "cartonId": unit.actor_id,
            "kind": unit.kind,
            "service": unit.service,
            "qty": unit.qty,
            "doorId": door_id,
        },
    )
    shipped_orders.add(unit.order_id)

    load.order_ids = sorted(set(load.order_ids) | shipped_orders)
    yield ctx.env.timeout(now - ctx.now)
    return now
