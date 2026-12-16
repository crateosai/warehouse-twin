"""Equipment flow — powered units go back to a charge bay when they have nothing to do.

Every other flow answers "how does work happen". This one answers what happens *between*
work, which until now had no answer at all: a unit finished its task wherever the task
ended and stood there for the rest of the day. The fidelity harness put a number on it —
51,638 equipment-on-equipment overlaps in the ship zone and 19,853 in storage, nearly all
of them units parked in a lane another unit needed. That is not a rendering artefact. It
is the model saying nothing about idle time, and the animation faithfully showing it.

The rule is the one a real DC runs: a powered unit that will be idle for more than a few
minutes returns to its assigned charge bay. Assigned, not nearest-free — a bank is laid
out with a position per unit, and assignment means two units cannot contend for a bay, so
the fix cannot introduce the class of collision it exists to remove.

Each unit is a process on the simulation clock, and its time between tasks
is ``unit`` below: take queued work, step off a blocking point, or wait — and after five
idle minutes, park. The decision is made as the idle time passes, not from a gap the
generator could see ahead of time.
"""

from __future__ import annotations

import facility as fac_mod
import shifts as shifts_mod
from sim import SimContext, Worker

#: Idle stretch that justifies the trip back. Shorter than this and the unit would spend
#: longer travelling than parked, which is why an operator would simply wait where they
#: are — so the model does too, and the harness's 3-minute idle threshold still sees a
#: unit sitting in a lane only when a human would have left it there.
PARK_AFTER_MS = 5 * 60_000

#: Plugging in and unplugging. Small, but it keeps the unit's timeline honest: parking is
#: work, and a unit recalled straight afterwards does not teleport out of the bay.
PARK_HANDLE_MS = 20_000

#: Location types where waiting blocks somebody else: the next unit has to use that exact
#: spot, so standing there is never right at any gap length.
#:
#: But "never stand here" is not the same as "drive to the charge bank". Making the park
#: unconditional from these points did exactly that, and bought a 64-second round trip to
#: the north wall to cover a 30-second gap — 125 times per picker per day, more driving
#: than the standing it replaced, and enough to distort travel distance and the traffic map
#: with it. Blocking points now send a unit to the nearest service stand instead, and the
#: charge bank stays what it is for: a genuinely idle unit.
#: A staging spot joined them with late binding: a jack that dropped its pallet
#: and has nothing queued now waits for work, and waiting in the lane it just filled put two
#: jacks on neighbouring spots 534 times in a day.
#: And a dock door (phase 6): a loader released when its trailer leaves stood on the door
#: point the next trailer's loader had to use — 2,594 samples of two loaders inside each
#: other when a loader was bound per unit.
BLOCKING_POINT_TYPES = frozenset({"PACK_INDUCT", "PACK_BUILD", "STAGE", "DOCK_OUT", "AMR_STATION"})

#: Where a unit steps aside to, per zone of the blocking point it is leaving.
STAND_TYPE_FOR_ZONE = {"PK": "PACK_STAND", "SS": "STAGE_STAND"}


def _blocking(ctx: SimContext, worker: Worker) -> bool:
    loc = ctx.fac.locations.get(worker.at)
    return loc is not None and loc.type in BLOCKING_POINT_TYPES


def _step_aside(ctx: SimContext, worker: Worker, at: int, hold_ms: int) -> bool:
    """Move a unit off a blocking point to the nearest service stand. Returns whether it did.

    A few metres, not a journey — which is the whole difference between this and parking.
    ``hold_ms`` is how long the stand is kept; a unit process holds it until it leaves.
    """
    here = ctx.fac.locations.get(worker.at)
    stand_type = STAND_TYPE_FOR_ZONE.get(here.zone if here else "")
    # A robot goes home to its spot in the apron rather than onto a person's stand.
    if here is None or stand_type is None or worker.equipment == "AMR":
        return False

    stands = [loc for loc in ctx.fac.locations.values() if loc.type == stand_type]
    if not stands:
        return False

    # Nearest *free* stand, not nearest. Nine pickers all choosing the closest one put
    # several on the same spot and cost more collisions than the standing-on-the-induct it
    # was fixing — the same "two workers, one physical point" the staging service line
    # already had to learn. `face_peek` answers when each frees without reserving it.
    # Held while the unit stands there, so only a stand free now will do; with none, the
    # caller sends the unit home. A stand another unit owns is never borrowed.
    owned = {v for k, v in ctx.stand_of.items() if k != worker.id}
    stands = [loc for loc in stands if ctx.face_peek(loc.id, at) <= at and loc.id not in owned]
    if not stands:
        return False
    stand = min(
        stands,
        key=lambda loc: (ctx.face_peek(loc.id, at), abs(loc.pos[0] - here.pos[0]), loc.id),
    )
    leg = ctx.move(worker.at, stand.id, worker.speed, at=at, who=worker)
    ctx.face_slot(stand.id, at + leg.dur_ms, hold_ms)
    ctx.log.emit(
        ts=at,
        type="EQUIPMENT_PARK",
        actor_id=worker.id,
        refs={},
        from_loc=worker.at,
        to_loc=stand.id,
        dur_ms=leg.dur_ms,
        payload={**leg.motion, "equipment": worker.equipment, "reason": "step-aside"},
    )
    worker.at = stand.id
    worker.free_at = max(worker.free_at, at + leg.dur_ms)
    return True


def bays(fac) -> tuple[list[str], list[str]]:
    """The two banks, each in x order. North serves the floor; dock serves the ship end."""
    north, dock = [], []
    for loc in fac.locations.values():
        if loc.type != "CHARGE" or loc.id.startswith("CHG-R"):
            continue
        (north if loc.id.startswith("CHG-N") else dock).append(loc.id)
    return sorted(north), sorted(dock)


def assign_bays(fac, master) -> dict[str, str]:
    """One bay per powered unit, deterministically.

    Loaders and shippers take the dock bank because their work never leaves the ship end
    and the walk to the north wall would be most of their idle time. Everything else takes the north
    bank in roster order, which puts each unit's bay near the aisles it works.

    Takes the facility and roster rather than the context because the assignment is needed
    before the resource pool exists: a shift starts with the equipment on charge, so a
    unit's bay is also where it stands at 06:00.
    """
    north, dock = bays(fac)
    # Robots charge at home spots in their module's apron, one each.
    robots = sorted(loc.id for loc in fac.locations.values() if loc.id.startswith("CHG-R"))
    assigned: dict[str, str] = {}
    if robots and fac_mod.AMR_MODULE is not None:
        # On a robot run the replenishment trucks work the module, and a truck steps off a robot
        # bay to its own bay after every drop (`replen._clear_robot_bay`): their bays are the
        # north bays nearest the module, taken before anyone else's.
        x0, x1, _, _ = fac_mod.amr_extent()
        near = sorted(north, key=lambda b: (abs(fac.locations[b].pos[0] - (x0 + x1) / 2), b))
        trucks = [rid for rid, res in sorted(master.resources.items()) if res.role == "REPLEN" and res.equipment]
        for rid, bay in zip(trucks, near):
            assigned[rid] = bay
        north = [b for b in north if b not in assigned.values()]
    # A pick cart is not charged; it has a parking spot in its module's apron (the cart
    # building), where it stands between tours.
    parks = sorted(loc.id for loc in fac.locations.values() if loc.type == "CART_PARK")
    n = d = r = c = 0

    for rid, res in sorted(master.resources.items()):
        if res.equipment is None or rid in assigned:
            continue
        if res.equipment == "PICK_CART":
            assigned[rid] = parks[c]
            c += 1
            continue
        if res.equipment == "AMR" and robots:
            assigned[rid] = robots[r]
            r += 1
            continue
        # Shippers work the ship end too — their bays belong in the dock bank, not the
        # north wall. Sending them across the building to charge meant they never went,
        # so two idle shippers stood in adjacent staging lanes instead: the largest
        # collision pair left in the building.
        if res.role in ("LOADER", "SHIPPER"):
            if d >= len(dock):
                raise RuntimeError(f"dock charge bank too small for the roster at {rid}")
            assigned[rid] = dock[d]
            d += 1
        else:
            if n >= len(north):
                raise RuntimeError(f"north charge bank too small for the roster at {rid}")
            assigned[rid] = north[n]
            n += 1
    return assigned


def unit(ctx: SimContext, worker: Worker):
    """A unit's life between tasks, as a process on the clock.

    Free, it steps off a blocking point at once, then takes the best queued task or waits.
    Five minutes idle and it drives to its charge bay. Nothing here knows when the next
    task will come — which is the point: the old rule parked on a gap it could see ahead.
    """
    env = ctx.env
    bay = ctx.charge_bays.get(worker.id)
    pool = ctx.pool
    while True:
        if worker.free_at > env.now:
            yield env.timeout(worker.free_at - env.now)
        now = ctx.now
        if not pool.disruptions.worker_available(worker.id, worker.role, worker.equipment, now):
            back = pool.disruptions.available_from(worker.id, worker.role, worker.equipment, now)
            if ctx.shifts is not None:
                # Work kept for this person's post waits for no one on a break (`Shifts.fits_post`).
                pool.reoffer_all(env)
            if back >= shifts_mod.FOREVER:
                # The shift is over: home, leaving the equipment on its bay.
                yield from _home(ctx, worker, bay)
                return
            yield env.timeout(back - now)
            continue
        req = pool.idle(env, worker)
        if req is None and _blocking(ctx, worker):
            # Nothing queued, and standing here blocks the next unit: off it at once.
            pool.leave_idle(worker)
            if not _step_aside(ctx, worker, now, hold_ms=PARK_AFTER_MS) and bay is not None:
                move = yield from ctx.go(lambda t: ctx.travel(worker, bay, at=t))
                _drive_to_bay(ctx, worker, now, bay, move)
            continue
        if req is None and ctx.on_idle is not None:
            # A day with work of its own for an idle unit (a top-off) offers it now; a task
            # given to it binds it at once and wakes it below.
            ctx.on_idle(worker)
        if req is None:
            leaves = ctx.shifts.leaves_at(worker.id) if ctx.shifts is not None else None
            if leaves is not None:
                # On shifts, an idle person waits no longer than their shift's end.
                waits = [worker.wake, env.timeout(max(0, leaves - now))]
                if bay is not None and worker.at != bay:
                    waits.append(env.timeout(PARK_AFTER_MS))
                yield env.any_of(waits)
                if not worker.wake.triggered and ctx.now >= leaves:
                    pool.leave_idle(worker)
                    continue
            elif bay is not None and worker.at != bay:
                yield worker.wake | env.timeout(PARK_AFTER_MS)
            else:
                yield worker.wake
            if not worker.wake.triggered:
                pool.leave_idle(worker)
                ctx.face_release(worker.at, ctx.now)
                move = yield from ctx.go(lambda t: ctx.travel(worker, bay, at=t))
                _drive_to_bay(ctx, worker, ctx.now, bay, move)
                continue
            req = worker.wake.value
            if req is None:
                # Cleared out of someone's way (`clear`): already on its way to its bay.
                continue
        ctx.face_release(worker.at, ctx.now)
        yield req.done
        if ctx.shifts is not None:
            ctx.shifts.done(worker.id)


def _home(ctx: SimContext, worker: Worker, bay: str | None):
    """The end of a person's shift: a powered unit, or a cart, back to its bay or parking spot,
    and any equipment taken for other work put back first (`shifts.kit`)."""
    if ctx.shifts is not None:
        yield from ctx.kit(worker, worker.role)
    if bay is not None and worker.at != bay and worker.equipment is not None:
        ctx.face_release(worker.at, ctx.now)
        move = yield from ctx.go(lambda t: ctx.travel(worker, bay, at=t))
        _drive_to_bay(ctx, worker, ctx.now, bay, move)


def clear(ctx: SimContext, worker_id: str) -> bool:
    """Send an idle unit to its bay now, because a move being planned needs its ground.

    The interrupt the idle process answers: in a real DC, the driver
    standing in the aisle is asked to move. Only an idle unit with a bay to go to, and not
    one already there, can be cleared; anyone at work moves on by itself.
    """
    worker = ctx.pool.worker(worker_id)
    bay = ctx.charge_bays.get(worker.id)
    if bay is None or worker.at == bay or not ctx.pool.is_idle(worker):
        return False
    ctx.pool.leave_idle(worker)
    ctx.face_release(worker.at, ctx.now)
    _drive_to_bay(ctx, worker, ctx.now, bay)
    worker.wake.succeed(None)
    return True


def _drive_to_bay(ctx: SimContext, worker: Worker, start: int, bay: str, move=None) -> None:
    if move is None:
        move = ctx.travel(worker, bay, at=start)
    else:
        start = move.start
    ctx.log.emit(
        ts=start,
        type="EQUIPMENT_PARK",
        actor_id=worker.id,
        from_loc=worker.at,
        to_loc=bay,
        dur_ms=move.dur_ms,
        payload={**move.motion, "equipment": worker.equipment},
    )
    worker.at = bay
    worker.free_at = start + move.dur_ms + PARK_HANDLE_MS
