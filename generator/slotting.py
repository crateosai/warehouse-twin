"""Slotting policies — which SKU gets which forward face.

Slotting is the highest-leverage decision in the building and the one with the most
visible consequence, which is why it earns a registry rather than a hardcoded ordering.
Every policy here answers one question: given the pick faces and the item master ranked by
velocity, in what order are the faces filled?

The evidence for it being the biggest lever is a defect. When faces were ordered by id,
the ranking walked aisle 0 end to end before touching aisle 1, so all 177 A-movers landed
in aisles 0-5 and eighteen aisles held nothing but C. The pick-density overlay lit up a
third of the building and left the rest dark, and travel went up accordingly. That accident
is now a named policy (``by_aisle``), because showing it next to the good one is the whole
argument for doing slotting properly.

A policy is a function from faces to an ordered list. It cannot see the SKUs, on purpose:
the ranking is the same in every policy, so a comparison isolates *placement* and nothing
else.
"""

from __future__ import annotations

from typing import Callable, Iterable, Protocol, Sequence

import facility as fac_mod


class SlottingStrategy(Protocol):
    """Orders the pick faces. The velocity-ranked item master is poured in at the top."""

    id: str

    def order(self, faces: Sequence) -> list: ...


def _by_aisle_runs(faces: Iterable) -> dict[int, list]:
    """Faces grouped by aisle, each run ordered by distance from the cross-aisle."""
    runs: dict[int, list] = {}
    for face in sorted(faces, key=lambda l: l.id):
        runs.setdefault(face.aisle, []).append(face)
    for run in runs.values():
        run.sort(key=lambda l: (abs(l.pos[2] - fac_mod.MID_CORRIDOR_Z), l.id))
    return runs


class GoldenZone:
    """Fast movers nearest the cross-aisle, in *every* aisle.

    How a DC actually slots: the shortest travel in a block is the end nearest the
    cross-aisle, so that is where the fast movers go — and there is one such position per
    aisle, so the A band spreads across the whole building rather than filling the aisles
    nearest the door. Ordering by (distance from the aisle head, aisle) does it directly.
    """

    id = "velocity"

    def order(self, faces: Sequence) -> list:
        runs = _by_aisle_runs(faces)
        out = []
        for rank in range(max((len(r) for r in runs.values()), default=0)):
            for aisle in sorted(runs):
                if rank < len(runs[aisle]):
                    out.append(runs[aisle][rank])
        return out


class ByAisle:
    """Fill one aisle completely before starting the next.

    The naive policy, and a real one — it is what you get from a WMS left on its defaults,
    or from a building slotted once at go-live and never revisited. The consequence is
    severe and easy to see: the velocity bands stratify by aisle, so the fast aisles jam
    and the slow ones stand empty.
    """

    id = "by_aisle"

    def order(self, faces: Sequence) -> list:
        runs = _by_aisle_runs(faces)
        return [face for aisle in sorted(runs) for face in runs[aisle]]


class Random:
    """No policy at all: velocity ignored, faces filled in a fixed shuffled order.

    The honest baseline. Travel under random slotting is what the building costs before
    anyone has thought about it, and it is the number the other two policies are worth.
    Deterministic despite the name — the shuffle is seeded from the face ids, so a
    comparison re-run gives the same building.
    """

    id = "random"

    def order(self, faces: Sequence) -> list:
        # Hashed on the id rather than drawn from the run's rng: slotting must not consume
        # random draws that later flows depend on, or changing the policy would also
        # change the order book and the comparison would be measuring two things.
        return sorted(faces, key=lambda l: (_stable_hash(l.id), l.id))


class ZoneBalanced:
    """A robot module's slots dealt out zone by zone; every other face as `velocity`.

    In a robot zone the associates stay put and the robots come to them, so what slotting has
    to even out is each associate's share of the work, not anyone's walk. Golden-zone slotting
    puts the fast movers at the front of every aisle, which in a robot module is the front zone
    of every pick aisle: half of all robot lines went to three of the nine zones, robots queued
    at those bays, and the back zones' associates waited for work. Here the ranking is dealt
    like cards, a slot to each zone in turn and to each of a zone's bays in turn, the shelves
    nearest waist height first, so every zone and every bay gets the same mix of fast and slow.
    """

    id = "zone_balanced"

    #: Height a person picks from most easily, metres; shelves are taken nearest it first.
    WAIST_M = 1.0

    def order(self, faces: Sequence) -> list:
        module = [f for f in faces if fac_mod.in_amr_module(f.aisle)]
        rest = [f for f in faces if not fac_mod.in_amr_module(f.aisle)]
        zones: dict[int, dict[str, list]] = {}
        for face in module:
            zones.setdefault(fac_mod.amr_zone_of(face), {}).setdefault(fac_mod.amr_bay(face.id), []).append(face)
        keyed = []
        for zone, bays in zones.items():
            for j, bay in enumerate(sorted(bays)):
                slots = sorted(bays[bay], key=lambda f: (abs(f.pos[1] - self.WAIST_M), f.id))
                keyed += [((q, j, zone), slot) for q, slot in enumerate(slots)]
        keyed.sort(key=lambda kv: (kv[0], kv[1].id))
        return [slot for _, slot in keyed] + GoldenZone().order(rest)


def _stable_hash(text: str) -> int:
    """FNV-1a. Python's ``hash`` is salted per process and would not reproduce."""
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return h


STRATEGIES: dict[str, Callable[[], SlottingStrategy]] = {
    "velocity": GoldenZone,
    "by_aisle": ByAisle,
    "random": Random,
    "zone_balanced": ZoneBalanced,
}


def strategy(name: str) -> SlottingStrategy:
    try:
        return STRATEGIES[name]()
    except KeyError:
        known = ", ".join(sorted(STRATEGIES))
        raise SystemExit(f"unknown slotting policy '{name}' (known: {known})") from None
