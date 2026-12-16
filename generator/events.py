"""Event constructors and the handling ledger — the JSON contract.

This module is the only place that knows the wire shape of a ``TwinEvent``. The flow
modules describe *what happens*; this decides how it is written down. Keeping that seam
means the operational model can be rewritten (rules-based today, SimPy tomorrow) without
touching the schema the app depends on.

Two rules the constructors enforce:

* Motion events carry ``fromLoc``/``toLoc``/``durMs`` and a baked ``path``, so the
  frontend interpolates a route it never computes.
* Ids are assigned in emission order and zero-padded, so sorting by ``(ts, id)`` gives a
  total order and ties break deterministically — which is exactly what the app validates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# Event types, grouped as the app's FLOWS registry groups them.
INBOUND_EVENTS = (
    "TRUCK_ARRIVE_GATE",
    "DOCK_ASSIGN",
    "TRUCK_DOCK",
    "UNLOAD_START",
    "UNLOAD_END",
    "RECEIPT_SCAN",
    "PUTAWAY_ASSIGN",
    "PUTAWAY_MOVE",
    "PUTAWAY_CONFIRM",
)
REPLEN_EVENTS = ("REPLEN_ASSIGN", "REPLEN_MOVE", "REPLEN_CONFIRM")
OUTBOUND_EVENTS = (
    "WAVE_RELEASE",
    "PICK_ASSIGN",
    "PICK_MOVE",
    "PICK_CONFIRM",
    "TOTE_TO_PACK",
    "PACK_START",
    "CARTONIZE",
    "PACK_COMPLETE",
    "LOAD_START",
    "LOAD_SCAN",
    "SHIP_CONFIRM",
)
#: A carton riding a takeaway belt to its sorter's divert: a motion event, the
#: carton the actor, as a conveyor control system would record it.
SORTATION_EVENTS = ("PALLETIZE", "CONVEY")
#: A tote shuttle module, as its own controller records it. ``ASRS_MOVE`` is one
#: tote's trip: out of storage to a station, on to another, back into storage, to or from
#: decant; the tote is the actor, and the shuttle and lift that carried it are named.
#: ``ASRS_DECANT`` books a tote's fill into the module, by the person who filled it.
#: ``GTP_OPEN`` puts a shipping carton into a position at a goods-to-person station.
ASRS_EVENTS = ("ASRS_MOVE", "ASRS_DECANT", "GTP_OPEN", "ASRS_STAFF")
#: Cart picking with a handheld (the cart building): a cart's cartons set up, and
#: closed onto the belt at the end of its tour.
CART_EVENTS = ("CART_SETUP", "CART_DROPOFF")
YARD_EVENTS = ("TRUCK_DEPART",)
EQUIPMENT_EVENTS = ("EQUIPMENT_PARK",)
#: A disruption has no actor and no motion — it is a window during which part of the
#: building could not be used. It rides the event log anyway, so a replay carries its
#: own causes and the view never has to be told the scenario out of band.
DISRUPTION_EVENTS = ("DISRUPTION",)
#: Collaborative robots. A robot's own travel and what it is doing; the person
#: who loads or unloads it is the actor of an induct or a drop-off, naming the robot. Picks
#: into a robot stay `PICK_CONFIRM`s, by the person who picked, naming the robot too.
AMR_EVENTS = ("AMR_MOVE", "AMR_STATE", "AMR_INDUCT", "AMR_DROPOFF")

ALL_EVENT_TYPES = frozenset(
    INBOUND_EVENTS
    + REPLEN_EVENTS
    + OUTBOUND_EVENTS
    + SORTATION_EVENTS
    + YARD_EVENTS
    + EQUIPMENT_EVENTS
    + DISRUPTION_EVENTS
    + AMR_EVENTS
    + ASRS_EVENTS
    + CART_EVENTS
)

#: Which system of record would have produced each event. All four are views over one
#: simulation, never independent generators.
SYSTEM_OF: dict[str, str] = {
    "TRUCK_ARRIVE_GATE": "YMS",
    "DOCK_ASSIGN": "YMS",
    "TRUCK_DOCK": "YMS",
    "TRUCK_DEPART": "YMS",
    "UNLOAD_START": "WMS",
    "UNLOAD_END": "WMS",
    "RECEIPT_SCAN": "WMS",
    "PUTAWAY_ASSIGN": "WMS",
    "PUTAWAY_MOVE": "WMS",
    "PUTAWAY_CONFIRM": "WMS",
    "REPLEN_ASSIGN": "WMS",
    "REPLEN_MOVE": "WMS",
    "REPLEN_CONFIRM": "WMS",
    "WAVE_RELEASE": "WMS",
    "PICK_ASSIGN": "WMS",
    "PICK_MOVE": "WMS",
    "PICK_CONFIRM": "WMS",
    "TOTE_TO_PACK": "WMS",
    "PACK_START": "WMS",
    "CARTONIZE": "WMS",
    "PACK_COMPLETE": "WMS",
    "PALLETIZE": "WMS",
    "CONVEY": "WCS",
    "LOAD_START": "TMS",
    "LOAD_SCAN": "TMS",
    "SHIP_CONFIRM": "OMS",
    "EQUIPMENT_PARK": "WMS",
    # Not a system of record at all — a disruption is an operational fact someone
    # observed. Attributing it to the WMS would be a small lie in the provenance.
    "DISRUPTION": "OPS",
    # The fleet manager: the system that dispatches robots, a record of its own beside the
    # WMS, as a robot deployment has. The integration a WMS builds is with this system.
    "AMR_MOVE": "FMS",
    "AMR_STATE": "FMS",
    "AMR_INDUCT": "FMS",
    "AMR_DROPOFF": "FMS",
    # A shuttle module's controller: a record of its own beside the WMS, which books stock
    # into the module and takes confirmations back from it.
    "ASRS_MOVE": "WCS",
    "ASRS_DECANT": "WCS",
    "GTP_OPEN": "WCS",
    "ASRS_STAFF": "WCS",
    "CART_SETUP": "WMS",
    "CART_DROPOFF": "WMS",
}


#: The labour ledger's task vocabulary, and the event that closes each task.
#:
#: A WMS labour report is a row per task, not a row per state change, so this is the
#: granularity a customer's export arrives at. Every role that touches freight must be
#: able to book its time against one of these; a role with no task type is a role whose
#: day the ledger cannot explain, which is how loaders, receivers and shippers came to be
#: absent from a labour log for eleven of the thirty-five people on the floor.
LEDGER_TASK_TYPES: dict[str, str] = {
    "PICK": "PICK_CONFIRM",
    "PACK": "PACK_COMPLETE",
    "PUTAWAY": "PUTAWAY_CONFIRM",
    "REPLEN": "REPLEN_CONFIRM",
    "UNLOAD": "RECEIPT_SCAN",
    "LOAD": "LOAD_SCAN",
    "STAGE": "PALLETIZE",
}

#: Robot runs add three: a robot's mission is its record of work, as a fleet
#: manager keeps one, and loading and unloading a robot are an inductor's tasks. Kept apart
#: from the set above because a conventional day has none of them, and that set is the one
#: every day must cover.
AMR_LEDGER_TASK_TYPES: dict[str, str] = {
    "MISSION": "AMR_DROPOFF",
    "INDUCT": "AMR_INDUCT",
    "DROPOFF": "AMR_DROPOFF",
    "BUILD": "PALLETIZE",
}

#: Every type a ledger row may carry. The app's `HandlingType` mirrors this, and the contract
#: test reads both from source.
#: A shuttle module and the cart picking it is compared with add three: a tote
#: filled at decant, and a shipping carton made ready and closed, which a station's operator
#: does at the station and a cart picker does at the cart. The same two carton tasks on both
#: sides, so the two buildings' labour reads like for like.
ASRS_LEDGER_TASK_TYPES: dict[str, str] = {
    "DECANT": "ASRS_DECANT",
    "CARTON_OPEN": "GTP_OPEN",
    "CARTON_CLOSE": "CARTONIZE",
}

TASK_VOCABULARY: dict[str, str] = {**LEDGER_TASK_TYPES, **AMR_LEDGER_TASK_TYPES, **ASRS_LEDGER_TASK_TYPES}


@dataclass
class EventLog:
    """Collects events and handling rows, then hands back sorted, wire-ready lists."""

    events: list[dict] = field(default_factory=list)
    handling: list[dict] = field(default_factory=list)
    _seq: int = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"E{self._seq:07d}"

    def emit(
        self,
        *,
        ts: int,
        type: str,
        actor_id: str | None = None,
        refs: dict[str, Any] | None = None,
        from_loc: str | None = None,
        to_loc: str | None = None,
        dur_ms: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict:
        if type not in ALL_EVENT_TYPES:
            raise ValueError(f"unknown event type: {type}")

        event: dict[str, Any] = {
            "id": self._next_id(),
            "ts": int(ts),
            "system": SYSTEM_OF[type],
            "type": type,
            "refs": {k: v for k, v in (refs or {}).items() if v is not None},
        }
        if actor_id is not None:
            event["actorId"] = actor_id
        if from_loc is not None:
            event["fromLoc"] = from_loc
        if to_loc is not None:
            event["toLoc"] = to_loc
        if dur_ms is not None:
            event["durMs"] = int(dur_ms)
        if payload:
            event["payload"] = {k: v for k, v in payload.items() if v is not None}

        self.events.append(event)
        return event

    def ledger(
        self,
        *,
        id: str,
        type: str,
        status: str,
        operator_id: str,
        sku: str,
        qty: int,
        from_loc: str,
        to_loc: str,
        zone: str,
        assigned_ts: int,
        start_ts: int,
        end_ts: int,
        travel_ms: int,
        handle_ms: int,
        event_ids: Iterable[str],
        equipment_id: str | None = None,
        wave_id: str | None = None,
        order_line_id: str | None = None,
        lpn: str | None = None,
        pick_type: str | None = None,
        exception: str | None = None,
    ) -> dict:
        """Record one completed handling action.

        A materialised view of the event chain, not a second source of truth: the same
        numbers the animation moves on. ``travelMs``/``handleMs`` is the split routing
        strategy moves, and the substrate for the whole pick-path story.

        ``event_ids`` names the events this row summarises, and is required. A view that
        cannot say what it is a view of can only be checked against the log by guessing at
        a join key, and the checks that resulted were correspondingly weak: quantities
        agreed per order line while nothing at all held the two clocks together. It is
        also the inverse map an ingested task log needs, since synthesising motion from a
        customer's rows means knowing which events each row is supposed to produce.
        """
        if type not in TASK_VOCABULARY:
            raise ValueError(f"unknown ledger task type: {type}")
        ids = list(event_ids)
        if not ids:
            raise ValueError(f"ledger row {id} names no events")

        row = {
            "id": id,
            "type": type,
            "status": status,
            "operatorId": operator_id,
            "sku": sku,
            "qty": int(qty),
            "fromLoc": from_loc,
            "toLoc": to_loc,
            "zone": zone,
            "assignedTs": int(assigned_ts),
            "startTs": int(start_ts),
            "endTs": int(end_ts),
            "travelMs": int(travel_ms),
            "handleMs": int(handle_ms),
            "eventIds": ids,
        }
        for key, value in (
            ("equipmentId", equipment_id),
            ("waveId", wave_id),
            ("orderLineId", order_line_id),
            ("lpn", lpn),
            ("pickType", pick_type),
            ("exception", exception),
        ):
            if value is not None:
                row[key] = value
        self.handling.append(row)
        return row

    # -- output ------------------------------------------------------------------------

    def sorted_events(self) -> list[dict]:
        """Total order by ``(ts, id)`` — exactly what the app's validator requires."""
        return sorted(self.events, key=lambda e: (e["ts"], e["id"]))

    def sorted_handling(self) -> list[dict]:
        return sorted(self.handling, key=lambda h: (h["endTs"], h["id"]))


def lpn(prefix: str, n: int) -> str:
    """Licence-plate number for a unit load (pallet, tote or carton)."""
    return f"{prefix}{n:06d}"
