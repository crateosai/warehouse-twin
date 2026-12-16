"""The shuttle system's own state and its storage rules.

Which tote stands in which position, what each holds, and the two decisions the system's
controller makes about storage: where a tote goes when it is put away, and which tote comes
out for a line. The building knows the system as one location; this is the detail behind
it, which a site's controller keeps and its warehouse system does not.

Positions are worked in pairs, the front position and the one behind it, and an aisle's
pairs are kept in order of access time: the lift's cycle to the pair's level plus the
shuttle's cycle to its place along the aisle. "Nearest the lifts" means first in that order.

A tote standing in front of the one wanted is set aside on its own level, which is all its
shuttle reaches, so every level of every aisle keeps free front positions for that: a store
that would take a level into its reserve goes to another level or aisle (``aside_reserve``).
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field

import numpy as np

import asrs_plan as ap

EMPTY = -1
#: The pairing key of a tote with nothing in it: empties pair with empties.
NO_SKU = -2


def tote_id(no: int) -> str:
    return f"TOTE-{no:05d}"


@dataclass
class Tote:
    no: int
    #: Compartments: one, two or four, each holding one SKU.
    div: int
    skus: list[str]
    qty: list[int]
    #: Units promised to released lines and not yet picked, by compartment.
    held: list[int]
    #: Storage position index, or -1 while the tote is out of storage.
    pos: int = -1
    #: Picked from since it was filled: the system finishes an opened tote before a full one.
    opened: bool = False
    #: Units a compartment holds when full, for the fill a viewer sees.
    full: int = 1
    #: ``stored`` in its position; ``claimed`` there for a trip not yet begun; ``out`` of
    #: storage; ``inbound`` to a position kept for it.
    state: str = "stored"

    @property
    def id(self) -> str:
        return tote_id(self.no)

    def free(self, sku: str) -> int:
        return sum(q - h for s, q, h in zip(self.skus, self.qty, self.held) if s == sku)

    def units(self) -> int:
        return sum(self.qty)

    def empty(self) -> bool:
        return not any(self.qty)

    def fill(self) -> float:
        return min(1.0, sum(self.qty) / max(1, self.full * len(self.qty)))


@dataclass
class AsrsSystem:
    plan: dict
    cfg: object
    #: Each SKU's place in velocity order as a share of the system's totes: 0 the fastest.
    rank: dict[str, float]
    #: 0, 1 or 2 for a SKU's velocity class, for the view.
    cls: dict[str, int]
    seed: int
    totes: dict[int, Tote] = field(default_factory=dict)
    by_sku: dict[str, list[int]] = field(default_factory=dict)
    #: The share of positions in use at the start of the day: where the slowest tote aims.
    fill: float = 0.7

    def __post_init__(self) -> None:
        g, cfg = self.plan, self.cfg
        levels, positions = g["levels"], g["positions"]
        self.aisles = g["aisles"]
        self.pairs = 2 * levels * positions
        level = np.tile(np.repeat(np.arange(levels), positions), 2)
        pos = np.tile(np.arange(positions), 2 * levels)
        lift = np.array([
            2 * ap.travel_ms(ap.lift_rise(l), cfg.lift_speed, cfg.lift_accel) + 2 * cfg.lift_transfer_ms
            for l in range(levels)
        ])
        shuttle = np.array([
            2 * ap.travel_ms(ap.shuttle_run(g, p), cfg.shuttle_speed, cfg.shuttle_accel) + 2 * cfg.shuttle_transfer_ms
            for p in range(positions)
        ])
        #: Access time of each pair, in the plan's own order, and the pairs best first.
        self.access_ms = lift[level] + shuttle[pos]
        self.order = np.argsort(self.access_ms, kind="stable")
        self.place_of = np.empty(self.pairs, np.int64)
        self.place_of[self.order] = np.arange(self.pairs)
        #: The level of each place.
        self.level_of_place = level[self.order]
        # By aisle and place (best first): the tote in the front position and the one behind
        # it, and the SKU each is kept with for pairing.
        shape = (self.aisles, self.pairs)
        self.front = np.full(shape, EMPTY, np.int64)
        self.rear = np.full(shape, EMPTY, np.int64)
        self.front_key = np.full(shape, EMPTY, np.int64)
        self.rear_key = np.full(shape, EMPTY, np.int64)
        self.sku_no: dict[str, int] = {}
        self.in_aisle: dict[str, list[int]] = {}
        self.aisle_totes = [0] * self.aisles
        #: Stored totes with nothing in them, which decant draws on.
        self.empties: set[int] = set()
        #: Rear positions kept for a tote on its way to be put away. The front of such a pair
        #: takes no set-aside until the tote has landed, since a tote set down in front of it
        #: would stand in its way.
        self.landing = np.zeros(shape, bool)
        #: Front positions free for a set-aside, by aisle and level: free, with nothing on its
        #: way to the position behind.
        self.room = np.full((self.aisles, levels), 2 * positions, np.int64)
        #: Room held for a tote on its way to an aisle, by aisle and level: taken out of ``room``
        #: as the tote leaves for the aisle (``hold``) and given back as it arrives (``release``),
        #: so no store made while it rides the loop takes the room it was sent for.
        self.held = np.zeros((self.aisles, levels), np.int64)
        #: The free front positions a store leaves on a level (``aside_reserve``), and never
        #: fewer than one, which is all a set-aside needs: a set-aside frees the position it
        #: leaves as it takes another, so only a store can take a level's last.
        self.keep = max(1, math.ceil(cfg.aside_reserve * 2 * positions))
        #: Stores that went into a level's reserve because the aisle the tote was sent to had
        #: no level with room outside it when the tote arrived. A tote in the day holds its room
        #: from the moment it leaves, so in the day this happens only when no aisle had room
        #: outside its reserve as the tote left. At the open and in the day, and set-asides that found no free front on
        #: their level but one in front of a tote already called, or across the aisle from the
        #: tote wanted. Reported with the day (``warnings``).
        self.reserve_stores = {"open": 0, "day": 0}
        self.opened = False
        self.called_asides = 0
        self.next_no = 1
        self.rng = np.random.default_rng([self.seed, zlib.crc32(b"asrs-storage")])

    # -- positions -----------------------------------------------------------------------

    def where(self, index: int) -> tuple[int, int, int]:
        """(aisle, place, depth) of a position index; place counts from the best pair."""
        pair, depth = divmod(index, 2)
        aisle, pair = divmod(pair, self.pairs)
        return aisle, int(self.place_of[pair]), depth

    def index(self, aisle: int, place: int, depth: int) -> int:
        return (aisle * self.pairs + int(self.order[place])) * 2 + depth

    def key(self, tote: Tote) -> int:
        if tote.empty():
            return NO_SKU
        sku = next(s for s, q in zip(tote.skus, tote.qty) if q)
        return self.sku_no.setdefault(sku, len(self.sku_no))

    def lead(self, tote: Tote) -> str | None:
        """The SKU a tote is stored by: its first compartment with stock."""
        return next((s for s, q in zip(tote.skus, tote.qty) if q), None)

    def stored(self) -> int:
        return sum(self.aisle_totes)

    def capacity(self) -> int:
        return self.aisles * self.pairs * 2

    # -- totes ----------------------------------------------------------------------------

    def new_tote(self, skus: list[str], qty: list[int], div: int, full: int) -> Tote:
        tote = Tote(self.next_no, div, list(skus), list(qty), [0] * len(qty), full=max(1, full))
        self.next_no += 1
        self.totes[tote.no] = tote
        for sku in skus:
            self.by_sku.setdefault(sku, []).append(tote.no)
        return tote

    def refill(self, tote: Tote, sku: str, qty: int, full: int) -> None:
        """An empty tote filled at decant: one compartment, one SKU."""
        for old in set(tote.skus):
            self.by_sku[old].remove(tote.no)
        tote.div, tote.skus, tote.qty, tote.held = 1, [sku], [qty], [0]
        tote.opened, tote.full = False, max(1, full)
        self.by_sku.setdefault(sku, []).append(tote.no)

    # -- where a tote goes -----------------------------------------------------------------

    def storable(self, aisle: int, floor: int) -> np.ndarray:
        """The places of ``aisle`` a tote can be stored in and leave more than ``floor`` free
        front positions on its level. A free front with a tote on its way to the position
        behind it costs nothing: no set-aside could use it until that tote lands."""
        free = self.front[aisle] == EMPTY
        return free & (self.landing[aisle] | (self.room[aisle][self.level_of_place] > floor))

    def _has_room(self, aisle: int, floor: int) -> bool:
        if (self.room[aisle] > floor).any():
            return True
        return bool(((self.front[aisle] == EMPTY) & self.landing[aisle]).any())

    def aisle_for(self, tote: Tote, inbound: list[int]) -> int | None:
        """The aisle a tote is sent to. Spread, a SKU's totes go where it has fewest, so no
        aisle holds a SKU alone; otherwise a SKU keeps to one home aisle. Only an aisle with
        a level that keeps its set-aside reserve after the store; when none has one, any that
        keeps a level's last free front."""
        # Room outside the reserve first, and only room a level holds now: a free front with a
        # tote landing behind it turns into room as that tote lands, and another store can take
        # it before this tote arrives, so it is no room to send a tote for.
        room = [a for a in range(self.aisles) if (self.room[a] > self.keep).any()]
        if not room:
            room = [a for a in range(self.aisles) if self._has_room(a, self.keep)]
        if not room:
            room = [a for a in range(self.aisles) if self._has_room(a, 1)]
        if not room:
            return None
        sku = self.lead(tote)
        if sku is None or self.cfg.aisle_spread:
            counts = self.in_aisle.get(sku, [0] * self.aisles) if sku else [0] * self.aisles
            return min(room, key=lambda a: (counts[a], inbound[a], self.aisle_totes[a], a))
        home = zlib.crc32(sku.encode()) % self.aisles
        return home if home in room else min(room, key=lambda a: (inbound[a], self.aisle_totes[a], a))

    def hold(self, aisle: int) -> int:
        """Hold room for a tote leaving for ``aisle``: one free front position on the level with
        most room, taken out of the room every other store sees until the tote arrives. While it
        rides the loop no other store can take that level below its reserve, so the room the
        aisle was chosen for is there when it arrives. The level, to give back (``release``)."""
        level = int(np.argmax(self.room[aisle]))
        self.room[aisle][level] -= 1
        self.held[aisle][level] += 1
        return level

    def release(self, aisle: int, level: int) -> None:
        """Give back the room held for a tote that has arrived at its aisle, just before its
        position is chosen."""
        if self.held[aisle][level] <= 0:
            raise RuntimeError(f"aisle {aisle} level {level} holds no room to give back")
        self.held[aisle][level] -= 1
        self.room[aisle][level] += 1

    def target(self, tote: Tote) -> float:
        """The place a tote aims for under velocity slotting: its SKU's place in velocity
        order, over the share of the aisle the system fills. An empty tote aims past them."""
        sku = self.lead(tote)
        share = 1.0 if sku is None else self.rank.get(sku, 1.0)
        return share * self.fill * self.pairs

    def choose(self, tote: Tote, aisle: int) -> int | None:
        """The position a tote is put in, in ``aisle``, by the slotting rule in force, on a
        level that keeps its set-aside reserve after it. When no level of the aisle can, one
        that keeps its last free front, which is counted; never a level's last."""
        rear = self.rear[aisle]
        ok = self.storable(aisle, self.keep)
        if not ok.any():
            ok = self.storable(aisle, 1)
            if not ok.any():
                return None
            self.reserve_stores["day" if self.opened else "open"] += 1
        if self.cfg.depth_pairing:
            paired = ok & ((rear == EMPTY) | (self.rear_key[aisle] == self.key(tote)))
            if paired.any():
                ok = paired
        places = np.flatnonzero(ok)
        if self.cfg.slotting == "random":
            place = int(places[self.rng.integers(len(places))])
        else:
            aim = 0.0 if self.cfg.slotting == "closest" else self.target(tote)
            place = int(places[np.argmin(np.abs(places - aim))])
        return self.index(aisle, place, 1 if rear[place] == EMPTY else 0)

    def put(self, tote: Tote, index: int) -> None:
        """Stand a tote in a position. A tote out of storage (``out``) is being put away: its
        position is kept for it until it lands (``landed``)."""
        aisle, place, depth = self.where(index)
        slots, keys = (self.rear, self.rear_key) if depth else (self.front, self.front_key)
        if slots[aisle][place] != EMPTY:
            raise RuntimeError(f"position {index} already holds tote {slots[aisle][place]}")
        if depth and self.front[aisle][place] != EMPTY:
            raise RuntimeError(f"position {index} is behind tote {self.front[aisle][place]}")
        level = self.level_of_place[place]
        if not depth and not self.landing[aisle][place]:
            self.room[aisle][level] -= 1
        elif depth and tote.state == "out":
            self.landing[aisle][place] = True
            self.room[aisle][level] -= 1
        slots[aisle][place], keys[aisle][place] = tote.no, self.key(tote)
        tote.pos = index
        self.aisle_totes[aisle] += 1
        if tote.empty():
            self.empties.add(tote.no)
        if (sku := self.lead(tote)) is not None:
            self.in_aisle.setdefault(sku, [0] * self.aisles)[aisle] += 1

    def take(self, tote: Tote, force: bool = False) -> int:
        """Remove a tote from its position; the position index it left. ``force`` takes a
        rear tote whose front position is kept for one that has not arrived yet."""
        index = tote.pos
        aisle, place, depth = self.where(index)
        slots, keys = (self.rear, self.rear_key) if depth else (self.front, self.front_key)
        if slots[aisle][place] != tote.no:
            raise RuntimeError(f"tote {tote.no} is not at position {index}")
        if depth and self.front[aisle][place] != EMPTY and not force:
            raise RuntimeError(f"tote {tote.no} is behind tote {self.front[aisle][place]}")
        slots[aisle][place], keys[aisle][place] = EMPTY, EMPTY
        level = self.level_of_place[place]
        if not depth and not self.landing[aisle][place]:
            self.room[aisle][level] += 1
        elif depth and self.landing[aisle][place]:
            self.landing[aisle][place] = False
            if self.front[aisle][place] == EMPTY:
                self.room[aisle][level] += 1
        tote.pos = -1
        self.aisle_totes[aisle] -= 1
        self.empties.discard(tote.no)
        if (sku := self.lead(tote)) is not None:
            self.in_aisle[sku][aisle] -= 1
        return index

    def landed(self, tote: Tote) -> None:
        """A tote put away has reached its position: the front of its pair is free for a
        set-aside again."""
        tote.state = "stored"
        aisle, place, depth = self.where(tote.pos)
        if depth and self.landing[aisle][place]:
            self.landing[aisle][place] = False
            if self.front[aisle][place] == EMPTY:
                self.room[aisle][self.level_of_place[place]] += 1

    def room_problems(self) -> list[str]:
        """Where the kept counts of free front positions disagree with the positions, and
        any level of any aisle with none: what the set-aside reserve rests on."""
        out = []
        for aisle in range(self.aisles):
            usable = (self.front[aisle] == EMPTY) & ~self.landing[aisle]
            counted = np.bincount(self.level_of_place[usable], minlength=self.room.shape[1])
            kept = self.room[aisle] + self.held[aisle]
            for level in np.flatnonzero(counted != kept):
                out.append(f"aisle {aisle} level {level}: {kept[level]} free front positions kept, {counted[level]} free")
            for level in np.flatnonzero(counted < 1):
                out.append(f"aisle {aisle} level {level} has no free front position")
        return out

    def warnings(self) -> list[str]:
        """What the set-aside reserve gave way on in the day, for the run to report."""
        out = []
        if self.reserve_stores["open"]:
            out.append(
                f"the shuttle system stocked {self.reserve_stores['open']} totes into its set-aside reserve at the open: "
                f"the aisle each was sent to had no level with room outside it when it arrived"
            )
        if self.reserve_stores["day"]:
            out.append(
                f"the shuttle system stored {self.reserve_stores['day']} totes into its set-aside reserve in the day: "
                f"no aisle had a level with room outside its reserve when each left for one"
            )
        if self.called_asides:
            out.append(
                f"the shuttle system set {self.called_asides} totes aside in front of a tote already called, or across the "
                f"aisle from the tote wanted: their level had no other free front position"
            )
        return out

    def blocker(self, tote: Tote) -> Tote | None:
        """The tote standing in front of a stored tote, if one is."""
        aisle, place, depth = self.where(tote.pos)
        if depth and self.front[aisle][place] != EMPTY:
            return self.totes[int(self.front[aisle][place])]
        return None

    def aside(self, tote: Tote) -> int:
        """Where a tote in the way is moved to: the nearest free position on its own level
        and side of its own aisle, which is all its shuttle reaches without a lift.

        Never the front of a pair whose rear tote is not standing there: a rear place is kept
        for a tote from the moment it is given one, minutes before the lift and the shuttle
        bring it, and a tote set aside in front of it in the meantime stood in its way. One
        day in three order books had one, eight seconds of shuttle travel against a minute
        and a quarter on the lift.

        A level always has a free front position with nothing on its way behind it, because
        no store takes a level's last (``choose``). When the only ones stand in front of a
        tote already called, or across the aisle from the tote wanted, which the nearest-first
        search passes over, the tote goes there and is counted: the called tote's own trip
        then sets it aside again.
        """
        g = self.plan
        aisle, side, level, pos, _ = ap.position_of(g, tote.pos)
        best = self._aside(aisle, side, level, pos, ("stored",), across=False)
        if best is None:
            best = self._aside(aisle, side, level, pos, ("stored", "claimed"), across=True)
            if best is None:
                raise RuntimeError(
                    f"level {level} of aisle {aisle} has no free front position: a store took its last ({self.room_problems()[:3]})"
                )
            self.called_asides += 1
        return best

    def _aside(self, aisle: int, side: int, level: int, pos: int, behind_ok: tuple[str, ...], across: bool) -> int | None:
        g = self.plan
        for p in sorted(range(g["positions"]), key=lambda p: (abs(p - pos), p)):
            for s in (side, 1 - side):
                if p == pos and (s == side or not across):
                    continue
                pair = (s * g["levels"] + level) * g["positions"] + p
                place = int(self.place_of[pair])
                if self.front[aisle][place] == EMPTY:
                    behind = int(self.rear[aisle][place])
                    if behind != EMPTY and self.totes[behind].state not in behind_ok:
                        continue
                    return self.index(aisle, place, 1 if behind == EMPTY else 0)
        return None

    # -- which tote comes out ----------------------------------------------------------------

    def source(self, sku: str, outbound: list[int]) -> Tote | None:
        """The stored tote a line for ``sku`` is drawn from: one that is not behind another
        SKU, from the aisle whose lift has least to do, an opened tote before a full one,
        and then the quickest to reach.

        An opened tote ranked ahead of the aisle with least to do was measured on four order
        books and not kept. It doubled the totes picked empty, 232 to 475 a day, and the day
        ended with 464 stored empty totes against 226. But the outbound lifts' spread went
        from 2.3 to 3.7 points, the busiest lift rose 0.7 points, more lines took two totes,
        and lines an hour of picker work fell on every book, 305.1 to 300.0."""
        best: tuple | None = None
        for no in self.by_sku.get(sku, ()):
            tote = self.totes[no]
            if tote.state != "stored" or tote.free(sku) <= 0:
                continue
            aisle, place, depth = self.where(tote.pos)
            blocked = False
            if depth and self.front[aisle][place] != EMPTY:
                ahead = self.totes[int(self.front[aisle][place])]
                if ahead.free(sku) > 0:
                    continue  # the front tote of the pair holds the same SKU: it comes out first
                blocked = True
            key = (blocked, outbound[aisle], not tote.opened, place, no)
            if best is None or key < best[0]:
                best = (key, tote)
        return best[1] if best else None

    def empty_source(self, outbound: list[int]) -> Tote | None:
        """A stored empty tote for decant: one with nothing in front of it, from the aisle
        whose lift has least to do, the quickest to reach. One behind another tote only when
        no other is left; its shuttle sets the one in front aside first. Skipped always, one
        stood behind a stock tote for the rest of a day while every decant station waited."""
        best: tuple | None = None
        for no in self.empties:
            tote = self.totes[no]
            if tote.state != "stored":
                continue
            aisle, place, depth = self.where(tote.pos)
            blocked = bool(depth and self.front[aisle][place] != EMPTY)
            key = (blocked, outbound[aisle], place, no)
            if best is None or key < best[0]:
                best = (key, tote)
        return best[1] if best else None

    def on_hand(self, sku: str) -> int:
        return sum(self.totes[no].free(sku) for no in self.by_sku.get(sku, ()))

    # -- as data -----------------------------------------------------------------------------

    def snapshot(self) -> list[list]:
        """Every tote as ``[number, position, compartments, [[sku, units], ...], class, fill]``."""
        out = []
        for no in sorted(self.totes):
            tote = self.totes[no]
            out.append([
                no, tote.pos, tote.div, [[s, q] for s, q in zip(tote.skus, tote.qty)],
                self.view_class(tote), round(tote.fill(), 2),
            ])
        return out

    def view_class(self, tote: Tote) -> int:
        """0, 1 or 2 for the velocity class a tote is drawn in, 3 for an empty one."""
        sku = self.lead(tote)
        return 3 if sku is None else self.cls.get(sku, 2)
