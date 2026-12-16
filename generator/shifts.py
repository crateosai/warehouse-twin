"""Shifts: who is on when, their breaks, and the moves between jobs (the shuttle study's new day).

A store-replenishment DC runs two overlapping day shifts, early and late, and a night shift for
decant and replenishment where the day cannot put back what it picks (`config.ShiftConfig`).
Each person works one shift. Their day has three gaps: a paid break, an unpaid lunch and a
second paid break, at times staggered across a role's people so that its crew in any hour is
fractional, as a warehouse system's labour plan shows it.

A gap is a real gap in the person's day. It is taken at the first moment they are free at or
after its time, for its full length: a person on a task finishes it first, and one standing
idle when it falls due takes it then. A person takes no new work after their shift ends and
finishes what is in hand. The last shift of a role keeps taking work that is waiting, as
overtime, so nothing the day started is left undone for want of a shift. Decant is the
exception: it stops when its people's shift ends (`flows/asrs.py`).

Availability is asked at the moment of use, as an absence window is (`disruptions.py`): the
pool binds no one who is off, and a person's own process waits out their gaps. The plan and the
gaps as taken go to the bundle (``meta.shifts``), and the study counts paid hours from them.

Moves: with ``moves`` on, a person with nothing of their own to do takes waiting work of
another role: a cart picker palletizes and loads, a replenishment driver puts away and
receives, a station operator decants (that last in `flows/asrs.py`, whose posts are not the
pool's). A person takes the equipment the work needs: a cart picker leaves the cart at its
parking spot and walks, and takes a spare pallet jack from the dock bank to load; a driver
keeps the reach truck.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import config
import demand as demand_mod
from disruptions import FOREVER

HOUR_MS = 3_600_000
MINUTE_MS = 60_000

#: People bound to a post, a goods-to-person station or a decant station: the shuttle flow
#: staffs its posts itself, and decant stops when its people's shift ends.
POSTED_ROLES = frozenset({"GTP_PICKER", "DECANTER"})

#: The work each role may take when it has none of its own (the study's design).
MOVES: dict[str, tuple[str, ...]] = {
    "CART_PICKER": ("PALLETIZER", "LOADER"),
    "REPLEN": ("PUTAWAY", "RECEIVER"),
    "GTP_PICKER": ("DECANTER",),
}

#: What a person moved to other work works with, by (their role, the work's role): None is on
#: foot. A driver keeps the reach truck: it puts away with it, and the twin's receiving is a scan
#: at the door, where a lift truck unloads as often as a pallet jack does.
KIT: dict[tuple[str, str], str | None] = {
    ("CART_PICKER", "PALLETIZER"): None,
    ("CART_PICKER", "LOADER"): "PALLET_JACK",
    ("REPLEN", "PUTAWAY"): "REACH_TRUCK",
    ("REPLEN", "RECEIVER"): "REACH_TRUCK",
    ("GTP_PICKER", "DECANTER"): None,
}

#: The roster field each resource comes from, by its id's prefix (`demand.build_resources`).
FIELD_OF_PREFIX = {
    "PK": "order_pickers", "CP": "case_pickers", "FL": "bulk_forklifts", "RT": "putaway_trucks",
    "RP": "replen_trucks", "PA": "packers", "RC": "receivers", "SH": "shippers", "LD": "loaders",
    "BOT": "robots", "ZP": "zone_pickers", "IN": "inductors", "PZ": "palletizers",
    "GP": "gtp_pickers", "DE": "decanters", "CA": "cart_pickers",
}

SHIFTS = ("early", "late", "night")

#: Roster fields that count machines, not people: a robot works no shift and takes no break, so
#: it has no place in the shift plan or in the paid hours counted from it.
MACHINES = frozenset({"robots"})


@dataclass(frozen=True)
class LanePost:
    """A task at one of a role's posts, such as a palletizer's group of sort lanes: ``post``
    maps a lane and the number of people sharing the lanes to the post that works it.
    With no ``post`` the lane is a post its people keep for the day, as a zone associate keeps
    a zone of a robot module (`sim.amr_posts`), and it is theirs among those on shift.
    ``place`` is where in such a zone the task is, where the zone is worked in cells: how far
    along the zone, of how many places (`cell_of`). None, the zone's people share all of it.
    ``walk_weight`` is how many seconds of a task's wait a second's walk to it counts for when a
    person chooses among the tasks waiting for them (`sim.Pool`): at 1 the one waiting longest
    goes first but for the walk, and the higher it is the more the nearest goes first."""

    role: str
    lane: int
    post: Callable[[int, int], int] | None
    place: tuple[int, int] | None = None
    walk_weight: int = 1


def cell_of(place: tuple[int, int], people: int) -> tuple[int, int]:
    """The cell a place along a zone is in when ``people`` keep the zone, and how many cells the
    zone then has. The zone's places are cut into equal runs of neighbours, a cell to each
    person, so each walks a few bays and the robots come to them; more people than places share
    the places round. Person ``i`` of the zone's people, in id order, keeps cell ``i % cells``.
    """
    index, places = place
    cells = max(1, min(people, places))
    return index * cells // places, cells


@dataclass
class Gap:
    """A break or a lunch in one person's day."""

    kind: str
    paid: bool
    scheduled: int
    length: int
    #: When it was taken; None until then.
    start: int | None = None

    @property
    def end(self) -> int:
        return (self.start if self.start is not None else self.scheduled) + self.length


@dataclass
class Person:
    id: str
    role: str
    field: str
    shift: str
    start: int
    end: int
    gaps: list[Gap]
    #: The last shift of the day with this role on it: it takes waiting work past its end.
    last: bool
    #: Works past its end on waiting work (the last shift, outside decant and the stations,
    #: which `flows/asrs.py` keeps).
    overtime: bool
    worker: object = field(default=None, repr=False)


def crew_plan(roster: config.RosterConfig, cfg: config.ShiftConfig) -> dict[str, dict[str, int]]:
    """Heads of each roster field by shift: the late and night crews as named, the rest early."""
    out: dict[str, dict[str, int]] = {s: {} for s in SHIFTS}
    for name in vars(roster):
        heads = getattr(roster, name)
        if not isinstance(heads, int) or isinstance(heads, bool):
            continue
        if name in MACHINES:
            if cfg.late_crew.get(name) or cfg.night_crew.get(name):
                raise config.ConfigError(f"shifts name a crew of roster.{name}, which are machines and work no shift")
            continue
        late, night = int(cfg.late_crew.get(name, 0)), int(cfg.night_crew.get(name, 0))
        if late + night > heads:
            raise config.ConfigError(
                f"shifts name {late} late and {night} night of roster.{name}, which has {heads}: lower the shift crews"
            )
        for shift, n in (("early", heads - late - night), ("late", late), ("night", night)):
            if n:
                out[shift][name] = n
    return out


class Shifts:
    """The day's shift plan, and each person's availability as the clock goes."""

    def __init__(self, master, workers: dict, cfg: config.ShiftConfig, roster: config.RosterConfig) -> None:
        self.cfg = cfg
        start = demand_mod.WINDOW_START
        hours = {"early": cfg.early_hours, "late": cfg.late_hours, "night": cfg.night_hours}
        self.windows = {s: (start + int(a * HOUR_MS), start + int(b * HOUR_MS)) for s, (a, b) in hours.items()}
        self.plan = crew_plan(roster, cfg)
        self.moves = cfg.moves
        by_field: dict[str, list[str]] = {}
        for rid in sorted(master.resources):
            prefix = rid.rsplit("-", 1)[0]
            by_field.setdefault(FIELD_OF_PREFIX.get(prefix, prefix), []).append(rid)
        shift_of: dict[str, str] = {}
        for name, rids in by_field.items():
            order = [s for s in SHIFTS for _ in range(self.plan[s].get(name, 0))]
            for rid, shift in zip(rids, order):
                shift_of[rid] = shift
        # The last shift of each role: the one that ends latest among the shifts it works. With
        # moves, a night shift whose people move to a role's work takes that work through the
        # night, so the role's own people go home at their shift's end rather than stay on: the
        # night's replenishment drivers put away what the late shift's putaway driver would have.
        ends: dict[str, int] = {}
        for rid, shift in shift_of.items():
            role = master.resources[rid].role
            ends[role] = max(ends.get(role, 0), self.windows[shift][1])
        if cfg.moves:
            for rid, shift in shift_of.items():
                if shift == "night":
                    for role in MOVES.get(master.resources[rid].role, ()):
                        if role in ends:
                            ends[role] = max(ends[role], self.windows[shift][1])
        # Gaps staggered over a role's people on a shift, in id order.
        turn: dict[tuple[str, str], int] = {}
        self.people: dict[str, Person] = {}
        for rid in sorted(shift_of):
            res = master.resources[rid]
            shift = shift_of[rid]
            a, b = self.windows[shift]
            n = turn.get((res.role, shift), 0)
            turn[(res.role, shift)] = n + 1
            offset = int((n % cfg.stagger_groups) * cfg.stagger_minutes * MINUTE_MS)
            gaps = [
                Gap("break", True, a + int(cfg.first_break_hours * HOUR_MS) + offset, int(cfg.break_minutes * MINUTE_MS)),
                Gap("lunch", False, a + int(cfg.lunch_hours * HOUR_MS) + offset, int(cfg.lunch_minutes * MINUTE_MS)),
                Gap("break", True, a + int(cfg.second_break_hours * HOUR_MS) + offset, int(cfg.break_minutes * MINUTE_MS)),
            ]
            gaps = [g for g in gaps if g.length > 0]
            last = b == ends[res.role]
            self.people[rid] = Person(
                id=rid, role=res.role, field=FIELD_OF_PREFIX.get(rid.rsplit("-", 1)[0], ""), shift=shift,
                start=a, end=b, gaps=gaps, last=last, overtime=last and res.role not in POSTED_ROLES,
                worker=workers.get(rid),
            )
        #: Heads of each role on each shift.
        self.crew: dict[tuple[str, str], int] = dict(turn)
        self._of_role: dict[str, list[Person]] = {}
        for p in self.people.values():
            self._of_role.setdefault(p.role, []).append(p)
        #: Each person's own equipment, as the roster gives it.
        self.home = {rid: res.equipment for rid, res in master.resources.items()}
        #: Spare pallet jacks: the dock bank's bays no one on the roster is given, and who has
        #: one now or has been given one to take (`kit`), and which each person holds.
        self.spares: dict[str, str | None] = {}
        self.spare_of: dict[str, str] = {}
        #: People given a task they have not finished (`take`, `done`).
        self.bound: set[str] = set()
        #: Whether a person holds work in hand at a post, which a gap waits for: a station's open
        #: cartons (set by the shuttle module, `flows/asrs.py`).
        self.holds = None

    # -- availability ------------------------------------------------------------------

    def person(self, rid: str) -> Person | None:
        return self.people.get(rid)

    def on_crew(self, role: str, at: int) -> list[Person]:
        """The role's people whose shift is on at ``at``, in id order; past every shift's end,
        the last shift's, who work on."""
        people = self._of_role.get(role, [])
        crew = [p for p in people if p.start <= at < p.end]
        return crew or [p for p in people if p.overtime and at >= p.end]

    def fits_post(self, worker, post: LanePost, at: int) -> bool:
        """Whether the worker may take a task at ``post``: the posts are shared out among the
        role's people on shift now, and a post whose holder is on a break or absent is anyone's.

        In a zone worked in cells (``post.place``) the task is its cell's own associate's while
        they are at work. While they are on a break the cell is the zone's other associates',
        and with none of the zone's at work it is anyone's, as a zone always was. A neighbour
        with nothing of their own waiting may take it too (`helps_post`)."""
        crew = self.on_crew(post.role, at)
        if not crew:
            return True
        if post.post is None:
            holders = [p for p in crew if getattr(p.worker, "zone", None) == post.lane]
            if post.place is not None:
                own = self.cell_crew(post, at, holders)
                if any(self.available(p.id, at) for p in own):
                    holders = own
        else:
            holders = [crew[post.post(post.lane, len(crew))]]
        return any(worker.id == holder.id for holder in holders) or not any(self.available(holder.id, at) for holder in holders)

    def zone_crew(self, role: str, zone: int, at: int) -> list[Person]:
        """The role's people on shift at ``at`` who keep ``zone``, in id order."""
        return [p for p in self.on_crew(role, at) if getattr(p.worker, "zone", None) == zone]

    def cell_crew(self, post: LanePost, at: int, crew: list[Person] | None = None) -> list[Person]:
        """Who keeps the cell a task at ``post`` is in, of the zone's people on shift at ``at``
        (``crew``, when the caller has them): one person, or those sharing the cell round."""
        if crew is None:
            crew = self.zone_crew(post.role, post.lane, at)
        cell, cells = cell_of(post.place, len(crew))
        return crew[cell::cells]

    def helps_post(self, worker, post: LanePost, at: int) -> bool:
        """Whether the worker may step into a cell next to their own for a task waiting there,
        having none of their own waiting (`sim.Pool`).

        One of the zone's associates on shift, whose own cell is the one before or after the
        task's: they pick for the neighbour whose robot would otherwise stand waiting beside
        them. No further than the next cell: from two cells away the walk takes longer than
        most waits. Nobody leaves their zone for another's: that is a walk round the rack end."""
        if post.post is not None or post.place is None:
            return False
        crew = self.zone_crew(post.role, post.lane, at)
        cell, cells = cell_of(post.place, len(crew))
        ids = [p.id for p in crew]
        return worker.id in ids and abs(ids.index(worker.id) % cells - cell) == 1

    def boundaries(self) -> list[int]:
        """Every time a shift starts or ends, when posts are shared out again."""
        return sorted({p.start for p in self.people.values()} | {p.end for p in self.people.values()})

    def _free_since(self, p: Person, at: int) -> int:
        worker = p.worker
        free = getattr(worker, "free_at", at) if worker is not None else at
        return min(at, free)

    def _busy(self, p: Person, at: int) -> bool:
        """At work at ``at``: given a task not yet done, booked until later, or holding work in
        hand at a post (`holds`)."""
        worker = p.worker
        if p.id in self.bound or (worker is not None and getattr(worker, "free_at", at) > at):
            return True
        return self.holds is not None and self.holds(p.id)

    def due(self, rid: str, at: int) -> bool:
        """Whether a gap of the person's has fallen due and not yet started: they finish what
        is in hand and take on nothing new."""
        p = self.people.get(rid)
        if p is None or at >= p.end:
            return False
        return any(g.start is None and g.scheduled <= at for g in p.gaps)

    def take(self, rid: str) -> None:
        """A person has been given a task: no gap starts until they are done with it."""
        self.bound.add(rid)

    def done(self, rid: str) -> None:
        """A person is between tasks again."""
        self.bound.discard(rid)

    def _gap(self, p: Person, at: int) -> Gap | None:
        """The gap the person is in at ``at``, taking any that has fallen due: from when they
        came free, at or after its time, and never inside the one before."""
        prev_end = p.start
        for g in p.gaps:
            if g.start is None:
                if g.scheduled > at or at >= p.end or self._busy(p, at):
                    return None
                g.start = max(g.scheduled, prev_end, self._free_since(p, at))
            if g.start <= at < g.end:
                return g
            if at < g.start:
                return None
            prev_end = g.end
        return None

    def available(self, rid: str, at: int) -> bool:
        p = self.people.get(rid)
        if p is None:
            return True
        if at < p.start:
            return False
        if at >= p.end:
            return p.overtime
        return self._gap(p, at) is None

    def available_from(self, rid: str, at: int) -> int:
        """When the person can next be given work, at or after ``at``; FOREVER once they have
        gone home."""
        p = self.people.get(rid)
        if p is None:
            return at
        t = at
        for _ in range(len(p.gaps) + 2):
            if t < p.start:
                t = p.start
                continue
            if t >= p.end:
                return t if p.overtime else FOREVER
            g = self._gap(p, t)
            if g is None:
                return t
            t = g.end
        return t

    def leaves_at(self, rid: str) -> int | None:
        """When the person goes home, if they do: their shift's end, unless they stay on."""
        p = self.people.get(rid)
        if p is None or p.overtime:
            return None
        return p.end

    def on_shift(self, rid: str, at: int) -> bool:
        """In their shift's hours, gaps aside."""
        p = self.people.get(rid)
        return p is None or p.start <= at < p.end

    def away(self, rid: str, at: int) -> bool:
        """Whether the person is off the floor at ``at``: not yet in, in a gap, or gone home,
        with no work in hand."""
        p = self.people.get(rid)
        return p is not None and not self._busy(p, at) and not self.available(rid, at)

    # -- the plan as a warehouse system's labour plan shows it ---------------------------

    def planned_heads(self, role: str, at: int) -> float:
        """People of a role on duty at ``at`` by the plan: in their shift, and not in a gap at
        its scheduled time."""
        n = 0
        for p in self.people.values():
            if p.role != role or not p.start <= at < p.end:
                continue
            if any(g.scheduled <= at < g.scheduled + g.length for g in p.gaps):
                continue
            n += 1
        return n

    # -- the bundle --------------------------------------------------------------------

    def export(self) -> dict:
        """The plan and the gaps as taken, for ``meta.shifts``."""
        used = sorted({p.shift for p in self.people.values()}, key=SHIFTS.index)
        return {
            "shifts": {s: {"start": self.windows[s][0], "end": self.windows[s][1]} for s in used},
            "crew": {s: dict(sorted(self.plan[s].items())) for s in used},
            "moves": self.moves,
            "people": {
                rid: {
                    "role": p.role,
                    "shift": p.shift,
                    "start": p.start,
                    "end": p.end,
                    "staysOn": p.last,
                    "gaps": [
                        {
                            "kind": g.kind, "paid": g.paid, "scheduled": g.scheduled, "minutes": round(g.length / MINUTE_MS, 2),
                            **({"start": g.start, "end": g.end} if g.start is not None else {}),
                        }
                        for g in p.gaps
                    ],
                }
                for rid, p in sorted(self.people.items())
            },
        }


def coverage(shifts: Shifts | None, role: str, heads: int, at: int, cap: int | None = None) -> float:
    """Planned heads of a role at work at ``at``: the whole roster without shifts."""
    n = float(heads) if shifts is None else shifts.planned_heads(role, at)
    return min(n, cap) if cap is not None else n


# -- moves ---------------------------------------------------------------------------------


def may_take(shifts: Shifts | None, worker, role: str) -> bool:
    """Whether this person may take waiting work of ``role``: their own, or, with moves on,
    one their role moves to with equipment they can have."""
    if worker.role == role:
        return True
    if shifts is None or not shifts.moves or role not in MOVES.get(worker.role, ()):
        return False
    want = KIT.get((worker.role, role))
    if want is not None and want != worker.equipment and worker.id not in shifts.spare_of:
        return any(holder is None for holder in shifts.spares.values())
    return True


def promise(shifts: Shifts | None, worker, role: str) -> None:
    """A person has been given waiting work of another role: a spare it needs is theirs now, so
    no one else is given it before they reach it."""
    if shifts is None:
        return
    shifts.take(worker.id)
    if worker.role == role:
        return
    want = KIT.get((worker.role, role))
    if want is None or want == worker.equipment or worker.id in shifts.spare_of:
        return
    bay = next((b for b, holder in sorted(shifts.spares.items()) if holder is None), None)
    if bay is None:
        raise RuntimeError(f"{worker.id} was given {role} work with no spare {want} free")
    shifts.spares[bay] = worker.id
    shifts.spare_of[worker.id] = bay


def kit(ctx, worker, role: str):
    """A process step: the person takes the equipment the work of ``role`` needs, putting down
    what they hold. Their own work takes their own equipment back from where they left it."""
    shifts: Shifts | None = getattr(ctx, "shifts", None)
    if shifts is None or not shifts.moves:
        return
    home = ctx.master.resources[worker.id].equipment
    want = home if role == worker.role else KIT.get((worker.role, role), worker.equipment)
    if worker.equipment == want:
        return
    if worker.equipment is not None:
        # Put down what is held: their own at its bay or parking spot, a spare where it was.
        spare = worker.equipment != home
        place = shifts.spare_of.get(worker.id) if spare else ctx.charge_bays.get(worker.id)
        if place is not None and place != worker.at:
            move = yield from ctx.go(lambda t: ctx.travel(worker, place, at=t))
            ctx.log.emit(
                ts=move.start, type="EQUIPMENT_PARK", actor_id=worker.id, from_loc=worker.at, to_loc=place,
                dur_ms=move.dur_ms, payload={**move.motion, "equipment": worker.equipment, "reason": "change-work"},
            )
            worker.at = place
            if move.start + move.dur_ms > ctx.now:
                yield ctx.env.timeout(move.start + move.dur_ms - ctx.now)
        if spare:
            shifts.spares[shifts.spare_of.pop(worker.id)] = None
        worker.equipment = None
    if want is None:
        return
    if want == home:
        place = ctx.charge_bays.get(worker.id)
    else:
        if worker.id not in shifts.spare_of:
            promise(shifts, worker, role)
        place = shifts.spare_of[worker.id]
    if place is not None and place != worker.at:
        src = worker.at
        walk = yield from ctx.go(lambda t: ctx.move(src, place, worker.speed, at=t, who=worker))
        ctx.log.emit(
            ts=walk.start, type="PICK_MOVE", actor_id=worker.id, refs={}, from_loc=src, to_loc=place,
            dur_ms=walk.dur_ms, payload={**walk.motion, "pickType": "EACH", "role": role, "equipment": None, "reason": "change-work"},
        )
        worker.at = place
        if walk.start + walk.dur_ms > ctx.now:
            yield ctx.env.timeout(walk.start + walk.dur_ms - ctx.now)
    worker.equipment = want
    worker.free_at = max(worker.free_at, ctx.now)
