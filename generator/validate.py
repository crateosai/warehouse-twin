"""The validation gate. A bundle that fails these does not ship.

We prevent contradictions by construction rather than by reconciliation, so these checks
are an assertion that the construction held — not a repair pass. Nothing here fixes data;
it either passes or the generator exits non-zero.

Four families:

1. **Referential integrity** — one id space; nothing exists without its parents.
2. **Conservation** — replaying the log from the opening balances never drives a location
   negative, and units shipped equal units picked.
3. **Causal ordering** — the log is totally ordered, and every effect follows its cause
   (a carton is cartonized before it is inducted, diverted and shipped).
4. **Continuity** — an actor's moves chain, so nothing teleports between events.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

MAX_REPORTED = 25


class ValidationFailure(RuntimeError):
    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        detail = "\n".join(f"  • {p}" for p in problems[:MAX_REPORTED])
        more = "" if len(problems) <= MAX_REPORTED else f"\n  … and {len(problems) - MAX_REPORTED} more"
        super().__init__(f"bundle failed {len(problems)} invariant check(s):\n{detail}{more}")


def validate_bundle(*, meta: dict, master: dict, events: list[dict], handling: list[dict]) -> list[str]:
    problems: list[str] = []
    problems += _referential_integrity(master, events)
    problems += _ordering(events)
    problems += _conservation(master, events)
    problems += _causality(events)
    problems += _continuity(master, events)
    problems += _ledger_consistency(events, handling)
    problems += _door_exclusivity(events)
    problems += _robots(events)
    problems += _door_outage(events)
    problems += _timelines(events)
    problems += _shuttle(meta, master, events)
    problems += _carts(meta, events)
    problems += _station_wait(events, handling)
    problems += _station_reuse(master, events, handling)
    problems += _tote_limits(meta, master, events)
    problems += _putaways(meta, events)
    problems += _raised_drops(master, events)
    problems += _window(meta, events, handling)
    problems += _scheduled_work(meta, master, events, handling)
    return problems


def _scheduled_work(meta: dict, master: dict, events: list[dict], handling: list[dict]) -> list[str]:
    problems = []
    people = (meta.get("shifts") or {}).get("people", {})
    for task in handling:
        person = people.get(task["operatorId"])
        if not person:
            continue
        # assignedTs may include queuing. The booked work starts no earlier than the
        # interval covering the task's recorded handling and travel.
        worked_from = max(task["assignedTs"], task["endTs"] - task["travelMs"] - task["handleMs"])
        if worked_from < person["start"]:
            problems.append(f"{task['id']}: work starts before {task['operatorId']}'s shift")
        for gap in person["gaps"]:
            if "start" in gap and worked_from < gap["end"] and task["endTs"] > gap["start"]:
                problems.append(f"{task['id']}: booked work overlaps {task['operatorId']}'s {gap['kind']}")
    trucks = master.get("trucks", {})
    if not trucks:
        return problems
    departures: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        payload = event.get("payload", {})
        if event["type"] == "TRUCK_DEPART" and (truck := payload.get("truckId")):
            departures[truck].append(event)
    for id_, truck in trucks.items():
        matches = departures.pop(id_, [])
        if len(matches) != 1:
            problems.append(f"{id_}: expected one scheduled departure, found {len(matches)}")
            continue
        event = matches[0]
        if (event["refs"].get("trailerId") != truck["trailerId"] or
                event["payload"].get("scheduledDepart") != truck["departs"] or event["ts"] < truck["departs"]):
            problems.append(f"{id_}: departure does not match its schedule or trailer")
    for id_ in departures:
        problems.append(f"{id_}: departure names an unknown scheduled truck")
    return problems


def _window(meta: dict, events: list[dict], handling: list[dict]) -> list[str]:
    """On a day of shifts (``meta.shifts``), every event and every ledger row lies inside the
    day's window, so the replay shows all of it and every check reads all of it. A night shift
    worked to 02:30 while the window closed at 18:00. Other days keep the fixed window and are
    not held to this here."""
    if "shifts" not in meta:
        return []
    start, end = meta["windowStart"], meta["windowEnd"]
    problems = []
    for e in events:
        if e["ts"] < start or e["ts"] + (e.get("durMs") or 0) > end:
            problems.append(f"{e['id']} {e['type']} at {e['ts']}+{e.get('durMs', 0)} lies outside the window {start} to {end}")
    for r in handling:
        if (r.get("assignedTs") or start) < start or (r.get("endTs") or end) > end:
            problems.append(f"ledger row {r['id']} ({r.get('assignedTs')} to {r.get('endTs')}) lies outside the window {start} to {end}")
    return problems


def _raised_drops(master: dict, events: list[dict]) -> list[str]:
    """A truck that sets a pallet into a raised position raises its mast to do it: the move
    names the position's level and the mast's run, and the task is not confirmed before the
    mast has gone up and come back down.

    A decant station's remainder handed back to reserve went by the replenishment task, whose
    move was written for a pick face on the floor: on order book 43 it set pallets into
    positions on level 1 with the mast never leaving the floor. Read from the log alone."""
    locations = master.get("locations") or {}
    confirms = {
        (e.get("refs") or {}).get("taskId"): e["ts"]
        for e in events if e["type"] in ("PUTAWAY_CONFIRM", "REPLEN_CONFIRM")
    }
    problems: list[str] = []
    for e in events:
        if e["type"] not in ("PUTAWAY_MOVE", "REPLEN_MOVE"):
            continue
        level = (locations.get(e.get("toLoc")) or {}).get("level") or 0
        if level <= 0:
            continue
        p = e.get("payload") or {}
        hoist = p.get("hoistMs")
        if p.get("level") != level or not isinstance(hoist, (int, float)) or hoist <= 0:
            problems.append(
                f"{e['id']}: {e['type']} sets a pallet into {e['toLoc']} on level {level} with the mast at "
                f"level {p.get('level')}, hoist {hoist}"
            )
        else:
            arrive = e["ts"] + int(e.get("durMs") or 0)
            confirm = confirms.get((e.get("refs") or {}).get("taskId"))
            if confirm is None or confirm - arrive < 2 * hoist or not arrive + hoist <= p.get("downAt", -1) <= confirm - hoist:
                problems.append(
                    f"{e['id']}: {e['type']} into {e['toLoc']} on level {level} is confirmed "
                    f"{None if confirm is None else confirm - arrive} ms after it arrives, with a {hoist} ms hoist each way"
                )
        if len(problems) >= MAX_REPORTED:
            break
    return problems


def _putaways(meta: dict, events: list[dict]) -> list[str]:
    """Under ``putaway_to: free`` (the cart building), every pallet scanned in is put
    away, and every pallet refused at receipt says why.

    Under ``slot`` a pallet of a SKU with no reserve and no bulk stayed on the receiving spot
    with no later event: 72 of 98 on one cart-pick day, and nothing noticed. Read from the log
    alone, and the rule from the day's own configuration.
    """
    if (((meta.get("config") or {}).get("policy") or {}).get("putaway_to")) != "free":
        return []
    problems: list[str] = []
    put = {(e.get("refs") or {}).get("lpn") for e in events if e["type"] == "PUTAWAY_CONFIRM"}
    for e in events:
        if e["type"] == "RECEIPT_SCAN" and (e.get("refs") or {}).get("lpn") not in put:
            if _waits_for_decant(meta, e):
                continue
            problems.append(f"{e['id']}: pallet {e['refs'].get('lpn')} is received and never put away")
        elif e["type"] == "UNLOAD_END":
            for refused in (e.get("payload") or {}).get("refused") or ():
                if not refused.get("reason"):
                    problems.append(f"{e['id']}: a pallet of {refused.get('sku')} is refused with no reason")
        if len(problems) >= MAX_REPORTED:
            break
    return problems


def _waits_for_decant(meta: dict, scan: dict) -> bool:
    """A lot of cases received into a shuttle building waits at receiving for decant, which may
    not reach it today: a warning (`_cases_waiting`), not a refusal."""
    return (scan.get("payload") or {}).get("kind") == "CASE" and (((meta.get("config") or {}).get("world") or {}).get("profile")) == "asrs"


def _cases_waiting(master: dict, events: list[dict]) -> list[str]:
    """Lots of cases received into a shuttle building that no decant station reached today."""
    if not master.get("asrs"):
        return []
    put = {(e.get("refs") or {}).get("lpn") for e in events if e["type"] == "PUTAWAY_CONFIRM"}
    waiting = [
        e for e in events
        if e["type"] == "RECEIPT_SCAN" and (e.get("payload") or {}).get("kind") == "CASE" and e["refs"].get("lpn") not in put
    ]
    if not waiting:
        return []
    units = sum(int(e["payload"].get("qty") or 0) for e in waiting)
    return [f"{len(waiting)} lots of cases ({units} units) received and still at receiving as the day ends: decant did not reach them"]


def warnings(*, master: dict, events: list[dict]) -> list[str]:
    """What a bundle may ship with and its reader must be told.

    The gate refuses a bundle that contradicts itself. These are days that add up and still
    fell short of something, which a study would otherwise average in without a word: two
    order books of ten used every empty tote the shuttle system had and stopped decant with
    336 and 618 units standing on its pallets, and the run said nothing.
    """
    return _decant_short(master, events) + _cases_waiting(master, events)


def _clock(ts: int) -> str:
    return datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%H:%M")


def _decant_short(master: dict, events: list[dict]) -> list[str]:
    """Decant short of empty totes: the system's stored empties ran out, a pallet went back
    to reserve for want of one, or units stood on a decant pallet when the day ended.

    Read from the bundle: what each tote holds, replayed from ``master.asrs`` through every
    decant and pick, and each trip into and out of storage; the decant pallets' stock is the
    inventory folded over the log.
    """
    system = master.get("asrs")
    if not system:
        return []
    out: list[str] = []
    storage = system["storage"]
    kind = {lid: loc.get("type") for lid, loc in master.get("locations", {}).items()}
    holds = {f"TOTE-{no:05d}": {sku: units for sku, units in skus} for no, _pos, _div, skus, *_ in system["totes"]}
    stored = sum(1 for no, pos, _div, skus, *_ in system["totes"] if pos >= 0 and not any(units for _, units in skus))
    changes: list[tuple[int, int, str]] = []
    brought = False
    for e in events:
        etype, p = e["type"], e.get("payload") or {}
        if etype == "REPLEN_CONFIRM" and kind.get(e.get("toLoc")) == "DECANT_PALLET":
            brought = True
        if etype == "ASRS_DECANT":
            holds[e["refs"]["lpn"]] = {e["refs"]["sku"]: int(p["qty"])}
        elif etype == "PICK_CONFIRM" and p.get("tote"):
            held = holds[p["tote"]]
            held[e["refs"]["sku"]] = held.get(e["refs"]["sku"], 0) - int(p["qty"])
        elif etype == "ASRS_MOVE" and not any(units > 0 for units in holds.get(e["actorId"], {}).values()):
            if e.get("fromLoc") == storage and e.get("toLoc") != storage:
                changes.append((e["ts"], -1, e["id"]))
            elif e.get("toLoc") == storage and e.get("fromLoc") != storage:
                changes.append((e["ts"] + int(e.get("durMs") or 0), 1, e["id"]))
        elif etype == "REPLEN_CONFIRM" and kind.get(e.get("fromLoc")) == "DECANT_PALLET":
            out.append(
                f"{e['fromLoc']}: {p.get('qty')} of {e['refs'].get('sku')} went back to reserve at {_clock(e['ts'])} "
                f"({e['id']}), for want of an empty tote to decant it into"
            )
    if stored <= 0 and brought:
        out.insert(0, "the shuttle system opens the day with no empty tote in storage: decant has only totes emptied at the stations")
    else:
        for ts, delta, event_id in sorted(changes):
            stored += delta
            if stored <= 0:
                out.insert(0, f"the shuttle system's stored empty totes ran out at {_clock(ts)} ({event_id}): decant had only totes emptied at the stations from then")
                break
    end, _ = fold_inventory(master, events)
    for key in sorted(end):
        loc, sku = key.split("|", 1)
        if kind.get(loc) == "DECANT_PALLET" and end[key] > 0:
            out.append(f"{loc} still holds {end[key]} of {sku} as the day ends: decant stopped with it on the pallet")
    return out


def _timelines(events: list[dict]) -> list[str]:
    """A motion timeline the path can be walked by.

    One whole millisecond per vertex, from 0, never going back, ending at ``durMs``. The app
    refuses the same things at load (``checkTimeline`` in ``runtime/load.ts``); checking here
    means a bad one never leaves the generator.
    """
    problems: list[str] = []
    for event in events:
        payload = event.get("payload") or {}
        timeline = payload.get("timeline")
        if timeline is None:
            continue
        path = payload.get("path")
        where = f"{event['id']} {event['type']}"
        if not isinstance(path, list) or len(timeline) != len(path):
            problems.append(f"{where}: timeline does not match its path")
        elif any(not isinstance(v, int) for v in timeline) or timeline[0] != 0:
            problems.append(f"{where}: timeline must be whole milliseconds from 0")
        elif any(b < a for a, b in zip(timeline, timeline[1:])):
            problems.append(f"{where}: timeline goes back")
        elif timeline[-1] != event.get("durMs"):
            problems.append(f"{where}: timeline ends at {timeline[-1]}, not durMs {event.get('durMs')}")
    return problems


# --------------------------------------------------------------------------------------


def _referential_integrity(master: dict, events: list[dict]) -> list[str]:
    problems: list[str] = []
    locations = master["locations"]
    skus = master["skus"]
    orders = master["orders"]
    loads = master["loads"]
    trailers = master["trailers"]

    order_lines = {line["id"] for order in orders.values() for line in order["lines"]}

    for e in events:
        for field in ("fromLoc", "toLoc"):
            loc = e.get(field)
            if loc is not None and loc not in locations:
                problems.append(f"event {e['id']}: unknown {field} '{loc}'")
        refs = e.get("refs", {})
        if (oid := refs.get("orderId")) and oid not in orders:
            problems.append(f"event {e['id']}: unknown orderId '{oid}'")
        if (lid := refs.get("loadId")) and lid not in loads:
            problems.append(f"event {e['id']}: unknown loadId '{lid}'")
        if (tid := refs.get("trailerId")) and tid not in trailers:
            problems.append(f"event {e['id']}: unknown trailerId '{tid}'")
        if (sku := refs.get("sku")) and sku not in skus:
            problems.append(f"event {e['id']}: unknown sku '{sku}'")
        if (ol := refs.get("orderLineId")) and ol not in order_lines:
            problems.append(f"event {e['id']}: unknown orderLineId '{ol}'")

    for load_id, load in loads.items():
        if load["doorId"] not in locations:
            problems.append(f"load {load_id}: unknown door '{load['doorId']}'")
        for oid in load["orderIds"]:
            if oid not in orders:
                problems.append(f"load {load_id}: unknown order '{oid}'")

    for key in master["inventory"]:
        loc_id, _, sku = key.partition("|")
        if loc_id not in locations:
            problems.append(f"opening inventory '{key}': unknown location")
        if sku not in skus:
            problems.append(f"opening inventory '{key}': unknown sku")

    # The same reference rules the app applies to a bundle's advance ship notices.
    for asn_id, asn in master.get("asns", {}).items():
        trailer = trailers.get(asn.get("trailerId"))
        if trailer is None or trailer.get("direction") != "IN" or trailer.get("asnId", asn_id) != asn_id:
            problems.append(f"asn {asn_id}: trailer '{asn.get('trailerId')}' is not its inbound trailer")
        if asn.get("doorId") not in locations:
            problems.append(f"asn {asn_id}: unknown door '{asn.get('doorId')}'")
        elif locations[asn["doorId"]].get("type") != "DOCK_IN":
            problems.append(f"asn {asn_id}: door '{asn['doorId']}' must be an inbound dock (DOCK_IN)")
        for line in asn.get("lines", []):
            if line.get("sku") not in skus:
                problems.append(f"asn {asn_id}: unknown sku '{line.get('sku')}'")

    return problems


def _ordering(events: list[dict]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    previous: dict | None = None
    for e in events:
        if e["id"] in seen:
            problems.append(f"duplicate event id '{e['id']}'")
        seen.add(e["id"])
        if previous is not None:
            if e["ts"] < previous["ts"]:
                problems.append(f"events out of order: {previous['id']} then {e['id']}")
            elif e["ts"] == previous["ts"] and e["id"] < previous["id"]:
                problems.append(f"tie at ts {e['ts']} not broken by id: {previous['id']} then {e['id']}")
        previous = e
    return problems


def fold_inventory(master: dict, events: list[dict]) -> tuple[dict[str, int], list[str]]:
    """Replay inventory exactly as the app's fold does: the end state, and every instant it
    went negative on the way. The gate reads the second; the site summary reads the first."""
    problems: list[str] = []
    inv: dict[str, int] = dict(master["inventory"])

    def key(loc: str, sku: str) -> str:
        return f"{loc}|{sku}"

    for e in events:
        sku = e.get("refs", {}).get("sku")
        qty = int((e.get("payload") or {}).get("qty") or 0)
        if not sku or not qty:
            continue

        etype = e["type"]
        if etype == "RECEIPT_SCAN" and e.get("toLoc"):
            inv[key(e["toLoc"], sku)] = inv.get(key(e["toLoc"], sku), 0) + qty
        elif etype in ("PUTAWAY_CONFIRM", "REPLEN_CONFIRM", "ASRS_DECANT"):
            if e.get("fromLoc"):
                k = key(e["fromLoc"], sku)
                inv[k] = inv.get(k, 0) - qty
                if inv[k] < 0:
                    problems.append(f"inventory negative at {k} after {e['id']} ({etype})")
            if e.get("toLoc"):
                k = key(e["toLoc"], sku)
                inv[k] = inv.get(k, 0) + qty
        elif etype == "PICK_CONFIRM" and e.get("fromLoc"):
            k = key(e["fromLoc"], sku)
            inv[k] = inv.get(k, 0) - qty
            if inv[k] < 0:
                problems.append(f"inventory negative at {k} after {e['id']} (PICK_CONFIRM)")

        if len(problems) >= MAX_REPORTED:
            break

    return inv, problems


def _conservation(master: dict, events: list[dict]) -> list[str]:
    """Replay inventory exactly as the app's fold does, and assert it never goes negative."""
    return fold_inventory(master, events)[1]


def _causality(events: list[dict]) -> list[str]:
    """Every effect follows its cause, per unit-load lineage."""
    problems: list[str] = []
    first_seen: dict[tuple[str, str], int] = {}

    #: (event type -> the types that must already have happened for this unit load; a tuple in
    #: place of a type means any one of them)
    requires = {
        "PALLETIZE": ("CARTONIZE",),
        # A carton rides the belt only once it is closed.
        "CONVEY": ("CARTONIZE",),
        "PACK_COMPLETE": ("PACK_START",),
        # A packed carton starts at a pack bench; a robot-picked one at the induct that put it on
        # its robot.
        # A carton filled at a goods-to-person station starts where it is scanned into its
        # position, and one filled on a cart where the cart is set up.
        "CARTONIZE": (("PACK_START", "AMR_INDUCT", "GTP_OPEN", "CART_SETUP"),),
        "REPLEN_CONFIRM": ("REPLEN_MOVE",),
        "PUTAWAY_CONFIRM": ("PUTAWAY_MOVE",),
        "PUTAWAY_MOVE": ("RECEIPT_SCAN",),
    }

    for e in events:
        # An induct names the cartons it puts on a robot in its payload, several to an event.
        if e["type"] == "AMR_INDUCT":
            for carton in (e.get("payload") or {}).get("cartons", ()):
                first_seen.setdefault((carton["lpn"], e["type"]), e["ts"])
        lpn = e.get("refs", {}).get("lpn") or (e.get("payload") or {}).get("cartonId")
        if not lpn:
            continue
        first_seen.setdefault((lpn, e["type"]), e["ts"])

    for e in events:
        lpn = e.get("refs", {}).get("lpn") or (e.get("payload") or {}).get("cartonId")
        if not lpn:
            continue
        # PALLETIZE covers three legs — a carton going onto the stand, the shipper
        # walking over, and the finished pallet moving to staging — and only the first is
        # about a carton. The other two name the *pallet*, which was never cartonized.
        if e["type"] == "PALLETIZE" and (e.get("payload") or {}).get("kind") != "CARTON":
            continue
        # A unit load can change identity (a tote is packed out into a carton). When it
        # does, the event names its parent and the chain continues through it.
        parent = (e.get("payload") or {}).get("parentLpn")
        for needed in requires.get(e["type"], ()):
            options = needed if isinstance(needed, tuple) else (needed,)
            seen = [first_seen.get((unit, option)) for unit in (lpn, parent) if unit for option in options]
            cause_ts = min((t for t in seen if t is not None), default=None)
            needed = " or ".join(options)
            if cause_ts is None:
                problems.append(f"{e['type']} for {lpn} has no preceding {needed}")
            elif cause_ts > e["ts"]:
                problems.append(f"{e['type']} for {lpn} precedes its {needed}")
            if len(problems) >= MAX_REPORTED:
                return problems

    # Every carton built must also leave the building — as itself, or aboard the pallet it
    # was built onto. Palletizing is an identity change like packing a tote out into a
    # carton, so the chain continues through the parent: a carton on a shipped pallet has
    # left, and a carton on a pallet that never shipped has not.
    cartonized = {lpn for (lpn, etype) in first_seen if etype == "CARTONIZE"}
    shipped = {lpn for (lpn, etype) in first_seen if etype == "SHIP_CONFIRM"}
    aboard: dict[str, str] = {}
    for e in events:
        if e["type"] != "PALLETIZE":
            continue
        pallet = (e.get("refs") or {}).get("lpn")
        for carton in (e.get("payload") or {}).get("consumed", ()):
            aboard[carton] = pallet
    left = shipped | {c for c, pallet in aboard.items() if pallet in shipped}
    for orphan in sorted(cartonized - left)[:MAX_REPORTED]:
        problems.append(f"carton {orphan} was cartonized but never shipped")

    return problems


#: Events whose reducer actually repositions its actor (they call ``applyMotion``).
#: Everything else — a dock assignment, a receipt scan, a pick confirmation — is
#: paperwork: it records that something happened, it does not move anybody. Continuity is
#: only meaningful over this set, because this is exactly what the renderer animates.
MOTION_EVENTS = frozenset({
    "PICK_ASSIGN", "PICK_MOVE", "TOTE_TO_PACK", "PACK_START", "LOAD_START", "LOAD_SCAN",
    "RECEIPT_SCAN",
    "UNLOAD_START", "PUTAWAY_ASSIGN", "PUTAWAY_MOVE",
    "REPLEN_ASSIGN", "REPLEN_MOVE",
    "PALLETIZE",
    "TRUCK_ARRIVE_GATE", "TRUCK_DOCK", "TRUCK_DEPART",
    "EQUIPMENT_PARK",
    "AMR_MOVE",
    "ASRS_MOVE",
})


def _continuity(master: dict, events: list[dict]) -> list[str]:
    """An actor's moves must chain: each motion starts where its last one ended.

    This is what makes the app's no-teleport property real rather than tautological. If it
    fails, something moved an actor without saying so — the exact defect that would show
    up on screen as a pallet appearing across the building.
    """
    problems: list[str] = []
    last_at: dict[str, str] = {}

    for e in events:
        actor = e.get("actorId")
        if not actor or e["type"] not in MOTION_EVENTS:
            continue
        from_loc, to_loc = e.get("fromLoc"), e.get("toLoc")
        if from_loc and (previous := last_at.get(actor)) and previous != from_loc:
            problems.append(
                f"actor {actor} jumps from {previous} to {from_loc} at {e['id']} ({e['type']})"
            )
            if len(problems) >= MAX_REPORTED:
                return problems
        if to_loc:
            last_at[actor] = to_loc
        elif from_loc:
            last_at[actor] = from_loc

    return problems


def _door_exclusivity(events: list[dict]) -> list[str]:
    """A dock door holds at most one trailer at a time.

    Replays door occupancy the way the app's yard reducer does: a trailer takes the door at
    DOCK_ASSIGN and releases it at TRUCK_DEPART. Overlap means two trailers are drawn in
    the same place, and it means the manifest at that door is ambiguous.
    """
    problems: list[str] = []
    occupied: dict[str, str] = {}

    for e in events:
        payload = e.get("payload") or {}
        door = payload.get("doorId")
        trailer = e.get("refs", {}).get("trailerId") or e.get("actorId")
        if not door or not trailer:
            continue

        if e["type"] == "DOCK_ASSIGN":
            holder = occupied.get(door)
            if holder is not None and holder != trailer:
                problems.append(
                    f"door {door} assigned to {trailer} at {e['id']} while still held by {holder}"
                )
                if len(problems) >= MAX_REPORTED:
                    return problems
            occupied[door] = trailer
        elif e["type"] == "TRUCK_DEPART" and occupied.get(door) == trailer:
            occupied.pop(door, None)

    return problems


def _door_outage(events: list[dict]) -> list[str]:
    """No trailer takes a door that is out of service.

    A disruption nobody enforces is worse than no disruption: the scenario reads as a
    two-hour outage, the replay shows trailers docking straight through it, and every
    comparison drawn against it measures nothing. That is what happened — the outage was
    asked about at the moment the door last became *free*, not at the moment a trailer
    wanted it, so an outage was honoured only if it happened to cover that instant. With
    every door declared out from 11:00 to 12:30, ten trailers still docked.

    Read from the log's own ``DISRUPTION`` events rather than from the config, so this
    checks the bundle a viewer gets rather than the intent behind it.
    """
    outages = [
        e["payload"]
        for e in events
        if e["type"] == "DISRUPTION" and (e.get("payload") or {}).get("kind") == "door_out"
    ]
    if not outages:
        return []

    problems: list[str] = []
    for e in events:
        if e["type"] != "DOCK_ASSIGN":
            continue
        door = (e.get("payload") or {}).get("doorId")
        for outage in outages:
            target = outage["target"]
            if (target == "*" or target == door) and outage["startMs"] <= e["ts"] < outage["endMs"]:
                problems.append(
                    f"door {door} taken at {e['id']} while out of service "
                    f"({outage['startMs']}–{outage['endMs']})"
                )
                if len(problems) >= MAX_REPORTED:
                    return problems
    return problems


def _ledger_consistency(events: list[dict], handling: list[dict]) -> list[str]:
    """The handling ledger is a view of the log, so it must agree with the log.

    Four things, and only the first was ever checked. The other three each correspond to
    a real defect this file certified as clean:

    * quantities per order line match their ``PICK_CONFIRM``s;
    * every row's window contains every event it names, which is the only statement that
      actually binds the two clocks together — before it, the ledger agreed with the log
      on *how much* and was free to disagree on *when*;
    * travel and handle time fit inside the task's elapsed time, so the three-way split of
      a task into travel, touch and wait is a partition rather than three loose numbers;
    * every person who appears in the log appears in the ledger, which is how eleven of
      thirty-five people on this floor — every loader, receiver and shipper — came to have
      a full shift of work and no labour record of it at all.
    """
    problems: list[str] = []

    by_id = {e["id"]: e for e in events}

    for row in handling:
        for event_id in row.get("eventIds", ()):
            event = by_id.get(event_id)
            if event is None:
                problems.append(f"handling row {row['id']} names unknown event {event_id}")
            elif event["ts"] < row["assignedTs"] or event["ts"] + event.get("durMs", 0) > row["endTs"]:
                problems.append(
                    f"handling row {row['id']} does not contain event {event_id} "
                    f"({event['type']} at {event['ts']}+{event.get('durMs', 0)} vs window "
                    f"{row['assignedTs']}..{row['endTs']})"
                )
            if len(problems) >= MAX_REPORTED:
                return problems
        if not row.get("eventIds"):
            problems.append(f"handling row {row['id']} names no events")

        elapsed = row["endTs"] - row["assignedTs"]
        if row["travelMs"] + row["handleMs"] > elapsed:
            problems.append(
                f"handling row {row['id']} books {row['travelMs'] + row['handleMs']} ms of "
                f"travel+handle into {elapsed} ms elapsed"
            )
        if len(problems) >= MAX_REPORTED:
            return problems

    # Anything with an id that is not freight is a person or a machine on the roster, and
    # a shift it worked is a shift the labour ledger has to be able to explain.
    freight = ("TOTE", "CTN", "PLT", "TRL", "CS")
    resources = {
        e["actorId"]
        for e in events
        if e.get("actorId") and not e["actorId"].startswith(freight)
    }
    booked = {row["operatorId"] for row in handling}
    for actor in sorted(resources - booked):
        problems.append(f"{actor} works in the event log but books no handling rows")
        if len(problems) >= MAX_REPORTED:
            return problems

    picked_units: dict[str, int] = defaultdict(int)
    for e in events:
        if e["type"] == "PICK_CONFIRM":
            line = e.get("refs", {}).get("orderLineId")
            if line:
                picked_units[line] += int((e.get("payload") or {}).get("qty") or 0)

    ledger_units: dict[str, int] = defaultdict(int)
    for row in handling:
        if row["type"] == "PICK" and row.get("orderLineId"):
            ledger_units[row["orderLineId"]] += row["qty"]

    for line in sorted(picked_units.keys() | ledger_units.keys()):
        units = picked_units.get(line, 0)
        if ledger_units.get(line, 0) != units:
            problems.append(
                f"handling ledger disagrees with event log for {line}: "
                f"{ledger_units.get(line, 0)} vs {units} units"
            )
        if len(problems) >= MAX_REPORTED:
            break

    for row in handling:
        if row["endTs"] < row["startTs"] or row["startTs"] < row["assignedTs"]:
            problems.append(f"handling row {row['id']} has non-monotonic timestamps")
            if len(problems) >= MAX_REPORTED:
                break

    return problems


def _bay(loc: str | None) -> str | None:
    """The bay a shelf slot is in; any other location is its own point."""
    if not loc:
        return loc
    head, sep, tail = loc.rpartition("-S")
    return head if sep and tail.isdigit() else loc


def _robots(events: list[dict]) -> list[str]:
    """Collaborative robots: what a robot carries and where it stands must add up.

    Three statements, each about something a viewer would see go wrong:

    * every carton put on a robot comes off that robot, so none is lost aboard or appears on a
      pallet from nowhere, and no robot carries more than its carrier holds;
    * a pick into a robot happens while that robot is parked at the bay it is picked from, not
      on its way there or already gone;
    * two robots never stand on one stopping point at once, a bay being one point however many
      slots it holds;
    * a truck replenishing a robot bay never stands at it while a robot stands at it or at the
      bay across the aisle, which a truck nosed in at a bay sweeps turning in and out.
    """
    problems: list[str] = []
    loaded: dict[str, str] = {}
    unloaded: set[str] = set()
    for e in events:
        payload = e.get("payload") or {}
        if e["type"] == "AMR_INDUCT":
            cartons = payload.get("cartons", ())
            capacity = 1 if payload.get("robotTop") == "tray" else 4
            if len(cartons) > capacity:
                problems.append(f"{payload.get('robot')} takes {len(cartons)} cartons at {e['id']}; its {payload.get('robotTop')} holds {capacity}")
            for carton in cartons:
                loaded[carton["lpn"]] = payload.get("robot")
        elif e["type"] == "AMR_DROPOFF":
            for carton in payload.get("cartons", ()):
                if loaded.get(carton["lpn"]) != payload.get("robot"):
                    problems.append(f"carton {carton['lpn']} comes off {payload.get('robot')} at {e['id']} but was not put on it")
                unloaded.add(carton["lpn"])
    for lpn in sorted(set(loaded) - unloaded):
        problems.append(f"carton {lpn} is put on {loaded[lpn]} and never taken off")
        if len(problems) >= MAX_REPORTED:
            return problems

    # Where each robot is parked, and from when to when: an arrival at a point until its next
    # move. A pick into it must fall inside a stay at the pick's face.
    stays: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    moving_since: dict[str, tuple[str, int]] = {}
    for e in events:
        if e["type"] not in ("AMR_MOVE", "EQUIPMENT_PARK") or not str(e.get("actorId", "")).startswith("BOT"):
            continue
        robot = e["actorId"]
        if robot in moving_since:
            point, arrived = moving_since[robot]
            stays[robot].append((point, arrived, e["ts"]))
        moving_since[robot] = (_bay(e.get("toLoc")), e["ts"] + int(e.get("durMs") or 0))
    for robot, (point, arrived) in moving_since.items():
        stays[robot].append((point, arrived, 1 << 62))

    for e in events:
        robot = (e.get("payload") or {}).get("robot")
        if e["type"] != "PICK_CONFIRM" or not robot:
            continue
        if not any(point == _bay(e.get("fromLoc")) and arrived <= e["ts"] <= left for point, arrived, left in stays.get(robot, ())):
            problems.append(f"pick {e['id']} into {robot} at {e.get('fromLoc')} while {robot} is not parked there")
            if len(problems) >= MAX_REPORTED:
                return problems

    by_point: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    for robot, spans in stays.items():
        for point, arrived, left in spans:
            if point and not point.startswith("CHG-"):
                by_point[point].append((arrived, left, robot))
    for point, spans in sorted(by_point.items()):
        spans.sort()
        for (a0, a1, ra), (b0, b1, rb) in zip(spans, spans[1:]):
            if b0 < a1 and ra != rb:
                problems.append(f"{ra} and {rb} both stand on {point} from {b0}")
                if len(problems) >= MAX_REPORTED:
                    return problems

    # A truck's stay at a robot bay: from the end of the move that brought it to a shelf slot
    # until its next move off it.
    moves: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        actor = str(e.get("actorId", ""))
        if actor and not actor.startswith("BOT") and e.get("durMs") and "path" in (e.get("payload") or {}):
            moves[actor].append(e)
    for truck, ms in sorted(moves.items()):
        for e, nxt in zip(ms, ms[1:] + [None]):
            bay = _bay(e.get("toLoc"))
            if e["type"] != "REPLEN_MOVE" or bay == e.get("toLoc"):
                continue
            arrived, left = e["ts"] + int(e["durMs"]), (nxt["ts"] if nxt is not None else 1 << 62)
            for point in (bay, _across(bay)):
                for r0, r1, robot in by_point.get(point, ()):
                    if r0 < left and arrived < r1:
                        problems.append(f"{truck} and {robot} both at {point} from {max(r0, arrived)}")
                        if len(problems) >= MAX_REPORTED:
                            return problems
    return problems


def _across(bay: str) -> str:
    """The bay facing this one across its aisle: block n's east face looks at block n+1's west."""
    if len(bay) != 6 or bay[0] != "A" or bay[3] not in "EW" or not (bay[1:3] + bay[4:]).isdigit():
        return bay
    aisle = int(bay[1:3])
    return f"A{aisle + 1:02d}W{bay[4:]}" if bay[3] == "E" else f"A{aisle - 1:02d}E{bay[4:]}"


def _shuttle(meta: dict, master: dict, events: list[dict]) -> list[str]:
    """A shuttle module: its totes, its machines and its stations must add up.

    Each statement is about something a viewer would see go wrong:

    * a tote is in one place. Its trips follow one another, each starting where the last
      ended; it leaves storage from the position it stands in, lands in a position nothing
      else stands in, and never passes through the tote in front of a rear position;
    * a shuttle makes one move at a time, and so does a lift;
    * totes riding the loop keep its pitch apart, and no two stand in one place at once;
    * a pick at a station is from the tote standing at its port, into the carton open in
      that position on its counter, and a tote never gives more than it holds;
    * what the system's own records say each SKU has in totes at the end of the day is what
      the building's inventory says the module holds.

    Read from the bundle alone: the opening totes in ``master.asrs``, the module's geometry in
    ``meta.layout.asrsModule``, and the log.
    """
    system = master.get("asrs")
    if not system:
        return []
    problems: list[str] = []
    module = (meta.get("layout") or {}).get("asrsModule") or {}
    storage = system["storage"]
    moves = [e for e in events if e["type"] == "ASRS_MOVE"]

    def name(no: int) -> str:
        return f"TOTE-{no:05d}"

    # -- where every tote is, and what it holds ---------------------------------------------
    occupant: dict[int, str] = {}
    contents: dict[str, dict[str, int]] = {}
    where: dict[str, str] = {}
    stands: dict[str, int | None] = {}
    for no, pos, _div, skus, *_ in system["totes"]:
        tote = name(no)
        if pos in occupant:
            problems.append(f"{tote} and {occupant[pos]} both open the day in position {pos}")
        occupant[pos] = tote
        contents[tote] = {sku: units for sku, units in skus}
        where[tote], stands[tote] = storage, pos

    # A position's comings and goings in time order: a tote leaves when its trip first moves
    # it, and lands when its trip ends. Leaving sorts before landing at the same instant.
    changes: list[tuple[int, int, str, int, str]] = []
    free_at: dict[str, int] = {}
    last_point: dict[str, tuple] = {}
    arrived: dict[str, int] = {}
    for e in moves:
        tote, p, ts = e["actorId"], e["payload"], e["ts"]
        kind, path, timeline = p.get("trip"), p["path"], p["timeline"]
        if tote not in where:
            problems.append(f"{e['id']}: {tote} is not one of the system's totes")
            continue
        if ts < free_at.get(tote, ts):
            problems.append(f"{e['id']}: {tote} starts a trip before its last one ended")
        if e.get("fromLoc") != where[tote]:
            problems.append(f"{e['id']}: {tote} leaves {e.get('fromLoc')} but stands at {where[tote]}")
        if tote in last_point and tuple(path[0]) != last_point[tote]:
            problems.append(f"{e['id']}: {tote} starts at {path[0]}, not where its last trip left it")
        if kind in ("retrieve", "supply", "relocate"):
            if stands[tote] != p.get("pos"):
                problems.append(f"{e['id']}: {tote} is taken from position {p.get('pos')} but stands in {stands[tote]}")
            still = next((i for i in range(len(path) - 1) if path[i + 1] != path[0]), 0)
            changes.append((ts + timeline[still], 0, tote, p.get("pos"), e["id"]))
        to = p.get("to") if kind == "relocate" else p.get("pos") if kind in ("return", "store") else None
        if to is not None:
            changes.append((ts + e["durMs"], 1, tote, to, e["id"]))
        stands[tote] = to
        where[tote] = e.get("toLoc")
        free_at[tote] = arrived[tote] = ts + e["durMs"]
        last_point[tote] = tuple(path[-1])
        if len(problems) >= MAX_REPORTED:
            return problems
    for at, landing, tote, pos, eid in sorted(changes):
        front = pos - 1 if pos % 2 else None
        if front is not None and occupant.get(front) is not None:
            problems.append(f"{eid}: {tote} passes through {occupant[front]}, which stands in front of position {pos}")
        if landing:
            if occupant.get(pos) is not None:
                problems.append(f"{eid}: {tote} lands in position {pos}, where {occupant[pos]} stands")
            occupant[pos] = tote
        else:
            if occupant.get(pos) != tote:
                problems.append(f"{eid}: {tote} leaves position {pos}, which holds {occupant.get(pos)}")
            occupant.pop(pos, None)
        if len(problems) >= MAX_REPORTED:
            return problems

    # -- one move at a time for every shuttle and every lift ---------------------------------
    legs: dict[tuple, list[tuple[int, int, str]]] = defaultdict(list)
    for e in moves:
        p = e["payload"]
        if p.get("sh"):
            legs[("shuttle", p["sh"]["a"], p["sh"]["l"])].append((e["ts"] + p["sh"]["t"][0], e["ts"] + p["sh"]["t"][-1], e["id"]))
        if p.get("lf"):
            legs[("lift", p["lf"]["a"], p["lf"]["k"])].append((e["ts"] + p["lf"]["t"][0], e["ts"] + p["lf"]["t"][-1], e["id"]))
    for machine, spans in legs.items():
        spans.sort()
        for (_, end, a), (start, _, b) in zip(spans, spans[1:]):
            if start < end:
                problems.append(f"{machine[0]} {machine[1:]} makes two moves at once: {a} and {b}")
                if len(problems) >= MAX_REPORTED:
                    return problems

    # -- totes on the loop keep their distance, and no two stand in one place ----------------
    conveyor = module.get("conveyor") or {}
    loop = (conveyor.get("runs") or [[]])[0]
    speed = (((meta.get("config") or {}).get("policy") or {}).get("asrs") or {}).get("conveyor_speed")
    rides: list[tuple[int, int, float, str, str]] = []
    holds: dict[tuple, list[tuple[int, int, str, str]]] = defaultdict(list)
    length = 0.0
    if len(loop) == 5 and speed:
        (wx, zn), (ex, _), (_, zs), _, _ = loop
        y = conveyor["y"]
        run, side = ex - wx, zn - zs
        length = 2 * (run + side)

        def along(q: list[float]) -> float | None:
            """How far round the loop a point is; ``None`` off it."""
            if q[1] != y:
                return None
            x, z = q[0], q[2]
            if z == zn and wx <= x <= ex:
                return x - wx
            if x == ex and zs <= z <= zn:
                return run + zn - z
            if z == zs and wx <= x <= ex:
                return run + side + ex - x
            if x == wx and zs <= z <= zn:
                return 2 * run + side + z - zs
            return None

        for e in moves:
            tote, path, timeline, ts = e["actorId"], e["payload"]["path"], e["payload"]["timeline"], e["ts"]
            for i in range(len(path) - 1):
                a, b, t0, t1 = path[i], path[i + 1], ts + timeline[i], ts + timeline[i + 1]
                if a == b:
                    if t1 > t0:
                        holds[tuple(a)].append((t0, t1, tote, e["id"]))
                    continue
                s0, s1 = along(a), along(b)
                # A ride on the loop is a move between two points on it along one of its sides.
                if s0 is not None and s1 is not None and (a[0] == b[0] or a[2] == b[2]) and t1 - t0 > 2:
                    rides.append((t0, t1, (s0 - speed * t0 / 1000.0) % length, tote, e["id"]))
    # A tote also stands where a trip left it until its next one starts.
    waits: dict[str, list[dict]] = defaultdict(list)
    for e in moves:
        waits[e["actorId"]].append(e)
    for tote, trips in waits.items():
        for a, b in zip(trips, trips[1:]):
            if a.get("toLoc") != storage and b["ts"] > a["ts"] + a["durMs"]:
                holds[tuple(a["payload"]["path"][-1])].append((a["ts"] + a["durMs"], b["ts"], tote, a["id"]))
    pitch = (conveyor.get("pitch") or 0.0) - 0.01
    rides.sort()
    active: list[tuple[float, str, int, str]] = []
    for t0, t1, phase, tote, eid in rides:
        active = [r for r in active if r[2] > t0 + 1]
        for other, who, _, oid in active:
            gap = abs(phase - other)
            if who != tote and min(gap, length - gap) < pitch:
                problems.append(f"{eid}: {tote} rides the loop {min(gap, length - gap):.2f} m from {who} ({oid})")
                if len(problems) >= MAX_REPORTED:
                    return problems
        active.append((phase, tote, t1, eid))
    for point, spans in holds.items():
        spans.sort()
        for (_, end, a, ea), (start, _, b, eb) in zip(spans, spans[1:]):
            if a != b and start + 1 < end:
                problems.append(f"{a} ({ea}) and {b} ({eb}) stand at {list(point)} at once")
                if len(problems) >= MAX_REPORTED:
                    return problems

    # -- picks, cartons and decant -----------------------------------------------------------
    trips_of: dict[str, list[dict]] = waits
    cursor: dict[str, int] = defaultdict(int)

    def standing(tote: str, at: int) -> str | None:
        """Where a tote stands at ``at``: where its latest trip to have ended took it, if its
        next has not started."""
        trips = trips_of.get(tote, [])
        i = cursor[tote]
        while i < len(trips) and trips[i]["ts"] + trips[i]["durMs"] <= at:
            i += 1
        cursor[tote] = i
        if i == 0 or (i < len(trips) and trips[i]["ts"] < at):
            return None
        return trips[i - 1].get("toLoc")

    open_at: dict[tuple, str] = {}
    for e in events:
        etype, p = e["type"], e.get("payload") or {}
        if etype == "GTP_OPEN":
            slot = (p["station"], p["slot"])
            if slot in open_at:
                problems.append(f"{e['id']}: {p['cartonId']} opens in {slot}, where {open_at[slot]} is still open")
            open_at[slot] = p["cartonId"]
        elif etype == "CARTONIZE" and p.get("station"):
            slot = (p["station"], p["slot"])
            if open_at.get(slot) != p["cartonId"]:
                problems.append(f"{e['id']}: {p['cartonId']} closes in {slot}, which holds {open_at.get(slot)}")
            open_at.pop(slot, None)
        elif etype == "PICK_CONFIRM" and p.get("station"):
            tote, sku, qty = p["tote"], e["refs"]["sku"], p["qty"]
            if standing(tote, e["ts"] - p.get("handleMs", 0)) != p["station"] or standing(tote, e["ts"]) != p["station"]:
                problems.append(f"{e['id']}: picked from {tote}, which is not standing at {p['station']}")
            if open_at.get((p["station"], p["slot"])) != e["refs"].get("lpn"):
                problems.append(f"{e['id']}: picked into {e['refs'].get('lpn')}, which is not open in its position")
            held = contents.get(tote, {})
            held[sku] = held.get(sku, 0) - qty
            if held[sku] < 0:
                problems.append(f"{e['id']}: {tote} gives {qty} of {sku} and does not hold them")
        elif etype == "ASRS_DECANT":
            tote, sku, qty = e["refs"]["lpn"], e["refs"]["sku"], p["qty"]
            if standing(tote, e["ts"]) != p["station"]:
                problems.append(f"{e['id']}: {tote} is filled at {p['station']} and is not standing there")
            held = contents.setdefault(tote, {})
            if any(v > 0 for v in held.values()):
                problems.append(f"{e['id']}: {tote} is filled at decant and is not empty")
            held[sku] = held.get(sku, 0) + qty
        if len(problems) >= MAX_REPORTED:
            return problems

    # -- the system's records against the building's -----------------------------------------
    in_totes: dict[str, int] = defaultdict(int)
    for held in contents.values():
        for sku, units in held.items():
            in_totes[sku] += units
    booked, _ = fold_inventory(master, events)
    prefix = f"{storage}|"
    for sku in sorted(set(in_totes) | {k[len(prefix):] for k in booked if k.startswith(prefix)}):
        if in_totes.get(sku, 0) != booked.get(prefix + sku, 0):
            problems.append(
                f"{sku}: totes hold {in_totes.get(sku, 0)} at the end of the day, and the building books {booked.get(prefix + sku, 0)} in {storage}"
            )
            if len(problems) >= MAX_REPORTED:
                break
    return problems


def _station_wait(events: list[dict], handling: list[dict]) -> list[str]:
    """A wait booked at a station is time its operator had nothing to do.

    A pick at a station carries how long the operator stood waiting for the tote. That time
    cannot be work the same operator booked: a carton opened while the tote was on its way is
    work, and counting it as waiting too books the same seconds twice. So a wait is never more
    than the gaps between the operator's booked work since the last wait was booked.
    """
    waits = {e["id"]: e for e in events if e["type"] == "PICK_CONFIRM" and (e.get("payload") or {}).get("station") and (e["payload"].get("waitMs") or 0) > 0}
    if not waits:
        return []
    problems: list[str] = []
    rows: dict[str, list[dict]] = defaultdict(list)
    for row in handling:
        rows[row["operatorId"]].append(row)
    for operator, booked in rows.items():
        booked.sort(key=lambda r: (r["startTs"], r["endTs"]))
        free, idle = None, 0
        for row in booked:
            if free is not None:
                idle += max(0, row["startTs"] - free)
            for event_id in row["eventIds"]:
                e = waits.get(event_id)
                if e is None:
                    continue
                if free is not None and e["payload"]["waitMs"] > idle:
                    problems.append(
                        f"{event_id}: {operator} books {e['payload']['waitMs']} ms waiting at {e['payload']['station']}, "
                        f"and stood idle {idle} ms since the last wait booked"
                    )
                idle = 0
            free = row["endTs"] if free is None else max(free, row["endTs"])
        if len(problems) >= MAX_REPORTED:
            break
    return problems


def _station_reuse(master: dict, events: list[dict], handling: list[dict]) -> list[str]:
    """A tote leaves a station's port with nothing an open line there still had to plan.

    The controller gives every open line at a station a tote, one already called to it that
    holds the SKU before a stored one. So a tote leaving the port holding units of a SKU
    leaves no line for that SKU unplanned in a carton that was open before its last pick
    there. A planner that stopped at the first line it could not call a tote for broke this
    for 475 lines in a day, and fetched the same tote back from storage for 155 of them.

    Read from the bundle: a tote stands at a port from the end of the trip that brought it
    to the start of its next; what it holds as it leaves is its opening contents with every
    decant and pick replayed; a line was planned when its pick rows' ``assignedTs`` say. A
    line with a part planned only after the tote started to leave was unplanned while it
    stood there.
    """
    system = master.get("asrs")
    if not system:
        return []
    stations = {lid for lid, loc in master.get("locations", {}).items() if loc.get("type") == "GTP_STATION"}
    opened: dict[str, tuple[str, int]] = {}
    for e in events:
        if e["type"] == "GTP_OPEN":
            opened[e["refs"]["lpn"]] = (e["payload"]["station"], e["ts"] + int(e.get("durMs") or 0))
    # Each line of a carton at a station, by station and SKU: when its carton finished opening,
    # and when its last part was planned.
    planned: dict[tuple[str, str], list] = {}
    for row in handling:
        if row["type"] == "PICK" and row.get("lpn") in opened:
            key = (row["orderLineId"], row["lpn"])
            had = planned.get(key)
            planned[key] = [row["sku"], row["assignedTs"] if had is None else max(had[1], row["assignedTs"])]
    lines: dict[tuple[str, str], list[tuple[int, int, str, str]]] = defaultdict(list)
    for (line, lpn), (sku, at) in planned.items():
        station, open_end = opened[lpn]
        lines[(station, sku)].append((open_end, at, line, lpn))

    # What each tote holds, event by event, and its stays at a port.
    held: dict[str, dict[str, int]] = {f"TOTE-{no:05d}": {sku: units for sku, units in skus} for no, _pos, _div, skus, *_ in system["totes"]}
    changes: dict[str, list[dict]] = defaultdict(list)
    trips: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        if e["type"] == "PICK_CONFIRM" and (e.get("payload") or {}).get("tote"):
            changes[e["payload"]["tote"]].append(e)
        elif e["type"] == "ASRS_DECANT":
            changes[e["refs"]["lpn"]].append(e)
        elif e["type"] == "ASRS_MOVE":
            trips[e["actorId"]].append(e)
    problems: list[str] = []
    for tote, moves in trips.items():
        now = dict(held.get(tote, {}))
        done = 0
        todo = changes.get(tote, [])
        for here, after in zip(moves, moves[1:]):
            if here["toLoc"] not in stations:
                continue
            station, came, left = here["toLoc"], here["ts"] + int(here.get("durMs") or 0), after["ts"]
            last = came
            while done < len(todo) and todo[done]["ts"] <= left:
                e = todo[done]
                sku, qty = e["refs"]["sku"], int(e["payload"].get("qty") or 0)
                if e["type"] == "ASRS_DECANT":
                    now = {sku: qty}
                else:
                    now[sku] = now.get(sku, 0) - qty
                    if e["payload"].get("station") == station and e["ts"] >= came:
                        last = max(last, e["ts"])
                done += 1
            for sku, units in now.items():
                if units <= 0:
                    continue
                for open_end, at, line, lpn in lines.get((station, sku), ()):
                    if open_end <= last and at > left:
                        problems.append(
                            f"{tote} left {station} holding {units} of {sku} while {lpn}, open there, "
                            f"still had {line} to plan ({here['id']})"
                        )
                        if len(problems) >= MAX_REPORTED:
                            return problems
    return problems


def _tote_limits(meta: dict, master: dict, events: list[dict]) -> list[str]:
    """No tote holds more than a tote can: its usable litres and its payload, as
    the configuration states them, as the day opens and each time decant fills one.

    Given one whole case regardless, 2,632 of 28,619 stock totes on one order book held more,
    295 of them more than the tote's outside volume. Read from the bundle: what each tote
    holds in ``master.asrs`` and each ``ASRS_DECANT``, each SKU's unit dimensions and weight in
    the item master, and the limits in ``meta.config.policy.asrs``. Picks only take units out,
    so these are the only times a tote can come to hold too much.
    """
    system = master.get("asrs")
    limits = ((meta.get("config") or {}).get("policy") or {}).get("asrs") or {}
    if not system or "tote_litres" not in limits:
        return []
    most_litres, most_kg = limits["tote_litres"], limits["tote_kg"]
    skus = master.get("skus", {})

    def load(contents) -> str | None:
        litres = kg = 0.0
        for sku, units in contents:
            dims = skus[sku]["dims"]
            litres += units * dims[0] * dims[1] * dims[2] * 1000.0
            kg += units * skus[sku]["weight"]
        if litres > most_litres + 1e-6 or kg > most_kg + 1e-6:
            return f"{litres:.1f} litres and {kg:.1f} kg, and a tote takes {most_litres:g} litres and {most_kg:g} kg"
        return None

    problems: list[str] = []
    for no, _pos, _div, contents, *_ in system["totes"]:
        over = load(contents)
        if over:
            problems.append(f"TOTE-{no:05d} opens the day holding {over}")
            if len(problems) >= MAX_REPORTED:
                return problems
    for e in events:
        if e["type"] == "ASRS_DECANT":
            over = load([(e["refs"]["sku"], int(e["payload"]["qty"]))])
            if over:
                problems.append(f"{e['id']}: decant fills {e['refs']['lpn']} with {over}")
                if len(problems) >= MAX_REPORTED:
                    return problems
    return problems


def _carts(meta: dict, events: list[dict]) -> list[str]:
    """Cart picking (the cart building): what a cart carries and where it stands
    must add up.

    Each statement is about something a viewer would see go wrong:

    * a cart carries no more cartons than it has positions, one to a position;
    * a pick goes into a carton that is on the cart, in the position the pick names;
    * a cart stands at the bay it picks from: its walk there ended before the pick. Where two
      carts work a bay, the bay's second stand (``<bay>-C2``) is at the bay too;
    * every carton set up on a cart is dropped off by that cart on the same tour, and is
      closed only after that;
    * one cart or truck stands at a bay at a time, one at a bay's second stand, and one cart
      at a station;
    * a bay's second stand is its way in, behind its own point: no cart stands there while a
      truck works the bay, and a cart there leaves only once no one stands at the bay's own
      point, which it would otherwise drive through.

    Read from the log alone, and a cart's size from the day's own configuration.
    """
    if not any(e["type"] == "CART_SETUP" for e in events):
        return []
    problems: list[str] = []
    positions = int((((meta.get("config") or {}).get("policy") or {}).get("cart") or {}).get("positions") or 8)
    aboard: dict[str, dict[str, tuple[int, str]]] = {}
    dropped: set[str] = set()
    #: Where each unit stands: the point, and when it got there.
    at: dict[str, tuple[str, int]] = {}
    stays: dict[str, list[tuple[int, int, str]]] = {}

    def moves_to(unit: str, point: str | None, leave: int, arrive: int) -> None:
        if unit in at:
            was, since = at[unit]
            stays.setdefault(was, []).append((since, leave, unit))
        at[unit] = (point or "", arrive)

    for e in events:
        kind, payload, refs = e["type"], e.get("payload") or {}, e.get("refs") or {}
        unit = e.get("actorId")
        if kind in ("PICK_MOVE", "EQUIPMENT_PARK") and payload.get("equipment") == "PICK_CART":
            moves_to(unit, _bay(e.get("toLoc")), e["ts"], e["ts"] + int(e.get("durMs") or 0))
        elif kind in ("REPLEN_ASSIGN", "REPLEN_MOVE", "EQUIPMENT_PARK", "EQUIPMENT_CHARGE") and unit and e.get("toLoc") and "path" in payload:
            moves_to(unit, _bay(e.get("toLoc")), e["ts"], e["ts"] + int(e.get("durMs") or 0))
        elif kind == "CART_SETUP":
            cart, lpn, slot = payload["cart"], refs["lpn"], payload["slot"]
            load = aboard.setdefault(cart, {})
            if any(s == slot for s, _ in load.values()):
                problems.append(f"{e['id']}: {cart} is given {lpn} in position {slot}, which already holds a carton")
            load[lpn] = (slot, refs.get("taskId") or "")
            if len(load) > positions:
                problems.append(f"{e['id']}: {cart} carries {len(load)} cartons, more than its {positions} positions")
        elif kind == "PICK_CONFIRM" and payload.get("cart"):
            cart, lpn = payload["cart"], refs.get("lpn")
            if aboard.get(cart, {}).get(lpn, (None, ""))[0] != payload.get("slot"):
                problems.append(f"{e['id']}: {cart} picks into {lpn}, which is not on the cart in position {payload.get('slot')}")
            bay = _bay(e.get("fromLoc"))
            here, since = at.get(cart, ("", 0))
            if here not in (bay, f"{bay}-C2") or since > e["ts"]:
                problems.append(f"{e['id']}: {cart} picks at {bay} but is not standing there")
        elif kind == "CART_DROPOFF":
            cart, load = payload["cart"], aboard.setdefault(payload["cart"], {})
            for carton in payload.get("cartons") or []:
                slot, task = load.pop(carton["lpn"], (None, None))
                if slot is None or task != refs.get("taskId"):
                    problems.append(f"{e['id']}: {cart} drops off {carton['lpn']}, which this tour did not set up")
                dropped.add(carton["lpn"])
            for lpn, (_, task) in list(load.items()):
                if task == refs.get("taskId"):
                    problems.append(f"{e['id']}: {cart} ends its tour with {lpn} still on the cart")
                    del load[lpn]
        elif kind == "CARTONIZE" and payload.get("cart") and refs.get("lpn") not in dropped:
            problems.append(f"{e['id']}: {refs.get('lpn')} is closed before {payload['cart']} dropped it off")
        if len(problems) >= MAX_REPORTED:
            return problems
    for cart, load in sorted(aboard.items()):
        for lpn in sorted(load):
            problems.append(f"{cart} sets up {lpn} and never drops it off")
    for unit, (point, since) in at.items():
        stays.setdefault(point, []).append((since, 1 << 62, unit))
    for point, held in sorted(stays.items()):
        # A parking spot and a charge bay are one unit's own; the floor in front of a door is not a point.
        bay = point[:-3] if point.endswith("-C2") else point
        if not (point.startswith("AMR-STATION-") or (len(bay) == 6 and bay[0] == "A" and bay[3] in "EW")):
            continue
        held.sort()
        for (a0, a1, a), (b0, b1, b) in zip(held, held[1:]):
            if a != b and b0 < a1 and (a.startswith("CA-") or b.startswith("CA-")):
                problems.append(f"{a} and {b} both at {point} from {b0}")
                if len(problems) >= MAX_REPORTED:
                    return problems
        if point == bay:
            continue
        for c0, c1, cart in held:
            for b0, b1, unit in stays.get(bay, ()):
                if not unit.startswith("CA-") and c0 < b1 and b0 < c1:
                    problems.append(f"{cart} at {point} while {unit} works {bay} from {max(c0, b0)}")
                elif unit != cart and b0 <= c1 < b1:
                    problems.append(f"{cart} leaves {point} at {c1} through {unit} at {bay}")
                if len(problems) >= MAX_REPORTED:
                    return problems
    return problems
