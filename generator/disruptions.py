"""Disruptions — the second kind of variant.

A policy change asks "what if we ran the day differently". A disruption asks "what if it
went wrong". Both are diffs against the same world, which is why they share the scenario
mechanism and the same comparison: the interesting question is not whether a door outage
hurts, but *how much*, and whether a different policy absorbs it better.

Everything here resolves against the simulation clock rather than being baked into the
roster or the door map at startup. A door that is out from 10:00 to 11:30 must be usable
at 09:59, which means the availability question has to be asked at the moment of use — the
same discipline the rest of the generator follows for every shared resource.

Each disruption also emits a ``DISRUPTION`` event, so the app can band the timeline and
mark the place without being told separately what the scenario was. A disruption the
viewer cannot see is indistinguishable from the simulation misbehaving.
"""

from __future__ import annotations

from dataclasses import dataclass

import config
from demand import WINDOW_START

#: When someone gone home for the day is next available: never today. `shifts.FOREVER` is this.
FOREVER = 1 << 62


@dataclass
class Disruptions:
    """The active disruptions, resolved against absolute simulation time."""

    door_out: tuple = ()
    worker_absent: tuple = ()
    equipment_down: tuple = ()
    trailer_late: tuple = ()
    #: The day's shifts (`shifts.py`), whose gaps and hours are asked here as an absence is;
    #: None on a day without them.
    shifts: object | None = None

    @classmethod
    def from_config(cls, cfg: config.SimulationConfig | None = None) -> "Disruptions":
        cfg = cfg or config.active()
        return cls(
            door_out=cfg.disruptions_of("door_out"),
            worker_absent=cfg.disruptions_of("worker_absent"),
            equipment_down=cfg.disruptions_of("equipment_down"),
            trailer_late=cfg.disruptions_of("trailer_late"),
        )

    @property
    def any(self) -> bool:
        return bool(self.door_out or self.worker_absent or self.equipment_down or self.trailer_late)

    # -- resolution --------------------------------------------------------------------

    @staticmethod
    def _covers(disruption, at: int) -> bool:
        return disruption.covers(at - WINDOW_START)

    @staticmethod
    def _matches(target: str, *candidates: str | None) -> bool:
        return target == "*" or any(target == c for c in candidates if c is not None)

    def door_blocked_until(self, door_id: str, at: int) -> int:
        """When this door becomes usable, given ``at``. Returns ``at`` if it is not out.

        A door under repair does not queue work, it refuses it: the trailer waits for the
        door to come back, or the dispatcher borrows another. Returning the end of the
        outage rather than a boolean lets both callers stay in the language they already
        speak — every door in this generator is scheduled by "free at".
        """
        blocked = at
        for outage in self.door_out:
            if not self._matches(outage.target, door_id):
                continue
            if self._covers(outage, blocked):
                _, end = outage.window_ms
                blocked = max(blocked, WINDOW_START + end)
        return blocked

    def worker_available(self, resource_id: str, role: str, equipment: str | None, at: int) -> bool:
        """Whether this person or unit can be given work at ``at``."""
        if self.shifts is not None and not self.shifts.available(resource_id, at):
            return False
        for absence in self.worker_absent:
            if self._matches(absence.target, resource_id, role) and self._covers(absence, at):
                return False
        for outage in self.equipment_down:
            if self._matches(outage.target, resource_id, equipment) and self._covers(outage, at):
                return False
        return True

    def available_from(self, resource_id: str, role: str, equipment: str | None, at: int) -> int:
        """When this person or unit can next be given work, at or after ``at``: FOREVER
        (`shifts.FOREVER`) once their shift is over and they have gone home."""
        earliest = at
        rounds = len(self.worker_absent) + len(self.equipment_down) + 1
        if self.shifts is not None:
            rounds += 8
        for _ in range(rounds):
            blocked = earliest
            if self.shifts is not None:
                blocked = self.shifts.available_from(resource_id, blocked)
                if blocked >= FOREVER:
                    return blocked
            for absence in self.worker_absent:
                if self._matches(absence.target, resource_id, role) and self._covers(absence, blocked):
                    _, end = absence.window_ms
                    blocked = max(blocked, WINDOW_START + end)
            for outage in self.equipment_down:
                if self._matches(outage.target, resource_id, equipment) and self._covers(outage, blocked):
                    _, end = outage.window_ms
                    blocked = max(blocked, WINDOW_START + end)
            if blocked == earliest:
                return earliest
            earliest = blocked
        return earliest

    def trailer_delay_ms(self, carrier_id: str | None, at: int) -> int:
        """How late a trailer for this carrier runs, in milliseconds."""
        delay = 0
        for late in self.trailer_late:
            if self._matches(late.target, carrier_id) and self._covers(late, at):
                delay = max(delay, int(late.delay_minutes * 60_000))
        return delay

    # -- reporting ---------------------------------------------------------------------

    def emit(self, log) -> None:
        """Put every disruption on the event log, so the replay can show its own causes."""
        for kind, items in (
            ("door_out", self.door_out),
            ("worker_absent", self.worker_absent),
            ("equipment_down", self.equipment_down),
            ("trailer_late", self.trailer_late),
        ):
            for i, item in enumerate(items):
                start, end = item.window_ms
                log.emit(
                    ts=WINDOW_START + start,
                    type="DISRUPTION",
                    actor_id=None,
                    refs={"taskId": f"DIS-{kind}-{i + 1:02d}"},
                    dur_ms=end - start,
                    payload={
                        "kind": kind,
                        "target": item.target,
                        "startMs": WINDOW_START + start,
                        "endMs": WINDOW_START + end,
                        "delayMinutes": item.delay_minutes if kind == "trailer_late" else None,
                        "description": _describe(kind, item),
                    },
                )


def _describe(kind: str, item) -> str:
    where = "any" if item.target == "*" else item.target
    minutes = int(item.duration_minutes)
    if kind == "door_out":
        return f"dock door {where} out of service for {minutes} min"
    if kind == "worker_absent":
        return f"{where} absent for {minutes} min"
    if kind == "equipment_down":
        return f"{where} out of service for {minutes} min"
    return f"{where} trailers running {int(item.delay_minutes)} min late"
