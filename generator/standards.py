"""Engineered labour standards for the dock-to-stock chain and the outbound chain the release plan
uses for synthetic warehouse studies.

A task's standard is its elements' normal times by how often each occurs, plus travel at the
twin's speeds over the building's own distances, plus an allowance for personal needs, fatigue
and delay (PF&D). The elements and the allowances are ``policy.standards``; the distances are
read off the building's floor graph; the mast runs at ``policy.physics.hoist_speed_mps``.

Two uses, kept apart so nothing is counted twice:

- **Handling times.** The study's handling-time draws are the normal times (`handling_times`),
  without the allowance. The simulation moves people over the floor itself, and its breaks,
  queues and waits are its own, so the time an allowance stands for is already spent there.
- **Planning windows.** Each window the release plan and the receiving plan use is a standard,
  allowance included (`Standards`): a truck's downstream time and staged-by time by its pallets,
  a truck's replenishment lead by the replenishment its lines are planned to need, a receipt's
  dock-to-stock time by its pallets, lots and cases. They replace the assumed figures only when
  ``policy.standards.on``; off, nothing here is read.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from types import SimpleNamespace

import config
import pallet as pallet_mod
import shifts as shifts_mod

SECOND_MS = 1000
#: Pick faces a replenishment fills case by case, and the pick media of a building.
FACE_TYPES = ("EACH_PICK", "CASE_PICK", "SHELF_SLOT", "AMR_SLOT")
#: Pairs of location kinds sampled for a mean distance, at most this many of each end.
_SAMPLE = 12


def on() -> bool:
    return config.active().policy.standards.on


@dataclass(frozen=True)
class Task:
    """One task's standard: ``elements`` (name, normal seconds, occurrences), travel and machine
    time in seconds, and the allowance that applies to the whole (machine time apart)."""

    name: str
    elements: tuple[tuple[str, float, float], ...]
    travel_s: float
    allowance: float
    machine_s: float = 0.0

    @property
    def normal_s(self) -> float:
        return sum(t * n for _, t, n in self.elements) + self.travel_s

    @property
    def standard_s(self) -> float:
        return self.normal_s * (1.0 + self.allowance) + self.machine_s

    @property
    def standard_ms(self) -> int:
        return int(round(self.standard_s * SECOND_MS))

    def to_json(self) -> dict:
        return {
            "elements": [{"element": e, "normalS": round(t, 2), "frequency": round(n, 3)} for e, t, n in self.elements],
            "travelS": round(self.travel_s, 2),
            "machineS": round(self.machine_s, 2),
            "allowance": self.allowance,
            "normalS": round(self.normal_s, 2),
            "standardS": round(self.standard_s, 2),
        }


def _in_trailer_s(s) -> float:
    """A truck's run into the trailer to a pallet and back out."""
    return 2 * s.trailer_depth_m / s.trailer_speed_mps


def handling_times(dock_run_m: float, std=None, physics=None) -> dict:
    """The simulation's handling times from the normal times (``policy.times`` fields, ms):
    what a run on a labour standards file computes for the fields no one set
    (`standards_file.derive_times`). No allowance (module docstring). ``dock_run_m`` is the
    building's mean run from an inbound door to its receiving spots, which the receiver drives
    out and back for each pallet and the simulation does not move them over."""
    s = std or config.active().policy.standards
    ph = physics or config.active().policy.physics
    ms = lambda v: int(round(v * SECOND_MS))  # noqa: E731
    spread = lambda v: [ms(v * (1 - s.spread)), ms(v * (1 + s.spread))]  # noqa: E731
    receive = (
        s.fork_floor_pickup_s + _in_trailer_s(s) + s.fork_floor_setdown_s + s.pallet_check_s + s.scan_s
        + 2 * dock_run_m / ph.forklift_speed
    )
    # A putaway or replenishment draw is halved by the simulation for its lift and for its
    # set-down: each half is a floor pickup or set-down, mean of the two, and its scan.
    floor_move = (s.fork_floor_pickup_s + s.fork_floor_setdown_s) / 2 + s.scan_s
    return {
        "receipt_pallet_ms": spread(receive),
        "receipt_lot_ms": spread(s.lot_check_s + s.scan_s),
        "receipt_case_ms": ms(s.case_floor_to_pallet_s),
        "putaway_ms": spread(2 * floor_move),
        "replen_ms": spread(2 * floor_move),
        "rack_handling_ms": ms(s.fork_rack_handling_s + s.scan_s),
        "slot_stop_ms": ms(s.slot_stop_s + s.scan_s),
        "slot_case_ms": ms(s.case_to_slot_s),
        "load_pickup_ms": ms(s.fork_floor_pickup_s + s.scan_s),
        "load_ms": spread(_in_trailer_s(s) + s.fork_floor_setdown_s),
        "carton_to_pallet_ms": ms(s.carton_to_pallet_s),
        # The shipper's task at a sort lane: label the pallet, wrap it, lift it, and at
        # staging set it down and scan the lane (the run between is the simulation's).
        "wrap_ms": ms(s.pallet_label_s + s.pallet_wrap_s + s.fork_floor_pickup_s + s.fork_floor_setdown_s + s.scan_s),
    }


def _ids(fac, kinds) -> list[str]:
    return sorted(loc.id for loc in fac.locations.values() if loc.type in kinds)


def _sample(ids: list[str]) -> list[str]:
    if len(ids) <= _SAMPLE:
        return ids
    step = len(ids) / _SAMPLE
    return [ids[int(i * step)] for i in range(_SAMPLE)]


def _mean_route(fac, a: list[str], b: list[str]) -> float:
    """Mean route length between two kinds of place, over an even sample of each."""
    total = n = 0
    for x in _sample(a):
        for y in _sample(b):
            total += fac.graph.route_length(x, y)
            n += 1
    return total / n if n else 0.0


def dock_run_m(fac) -> float:
    """The building's mean run from an inbound door to its receiving spots, metres."""
    from flows import inbound as inbound_flow

    holder = SimpleNamespace(fac=fac)
    runs = [
        fac.graph.route_length(door, spot)
        for door in _ids(fac, ("DOCK_IN",))
        for spot in inbound_flow._receiving_spots(holder, door)
    ]
    return sum(runs) / len(runs) if runs else 0.0


def distances(fac) -> dict[str, float]:
    """The building's distances the standards travel, metres, from its floor graph."""
    faces = _ids(fac, FACE_TYPES)
    decant = _ids(fac, ("DECANT_PALLET",))
    reserve = _ids(fac, ("RACK_RESERVE",))
    receiving = _ids(fac, ("RECEIVING",))
    stations = _ids(fac, ("GTP_STATION",)) or _ids(fac, ("AMR_STATION",))
    sorts = _ids(fac, ("SORT_STAND",))
    levels = [loc.level or 0 for loc in fac.locations.values() if loc.type == "RACK_RESERVE"]
    return {
        "dockRun": dock_run_m(fac),
        "receivingToReserve": _mean_route(fac, receiving, reserve),
        # Where a pallet from reserve is taken: the pick faces, or a decant station's pallet.
        "reserveToFace": _mean_route(fac, reserve, decant or faces),
        # Where a receipt's cases go: on a tour of the pick faces, or to decant.
        "receivingToFace": _mean_route(fac, receiving, decant or faces),
        "sortToStage": _mean_route(fac, sorts, _ids(fac, ("STAGE",))),
        "stageToDoor": _mean_route(fac, _ids(fac, ("STAGE",)), _ids(fac, ("DOCK_OUT",))),
        # The belt from the farthest picking station to the sort, for the conveyor's time.
        "belt": max((fac.graph.route_length(a, b) for a in stations for b in sorts), default=0.0),
        "meanReserveLevel": sum(levels) / len(levels) if levels else 0.0,
    }


class Standards:
    """The day's standards in one building: the task table, and the planning windows built from
    it. Made once a run (`of`)."""

    def __init__(self, ctx) -> None:
        cfg = config.active()
        s, ph = cfg.policy.standards, cfg.policy.physics
        self.ctx = ctx
        self.cfg = s
        self.d = d = distances(ctx.fac)
        fork = ph.forklift_speed
        eq, man = s.equipment_allowance, s.manual_allowance
        mast = 2 * d["meanReserveLevel"] * ph.level_height_m / ph.hoist_speed_mps
        self.shuttle = bool(_ids(ctx.fac, ("DECANT_PALLET",)))
        t = {}
        t["receive_pallet"] = Task("receive_pallet", (
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("fork_floor_setdown", s.fork_floor_setdown_s, 1),
            ("pallet_check", s.pallet_check_s, 1), ("scan", s.scan_s, 1),
        ), _in_trailer_s(s) + 2 * d["dockRun"] / fork, eq)
        t["receive_lot"] = Task("receive_lot", (("lot_check", s.lot_check_s, 1), ("scan", s.scan_s, 1)), 0.0, man)
        t["receive_case"] = Task("receive_case", (("case_floor_to_pallet", s.case_floor_to_pallet_s, 1),), 0.0, man)
        t["putaway_pallet"] = Task("putaway_pallet", (
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("scan", s.scan_s, 2), ("fork_rack_handling", s.fork_rack_handling_s, 1),
        ), 2 * d["receivingToReserve"] / fork + mast, eq)
        # A mixed pallet of cases: to the faces on a tour (the cart building) or to decant.
        t["putaway_cases_tour"] = Task("putaway_cases_tour", (
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("scan", s.scan_s, 1),
        ), 2 * d["receivingToFace"] / fork, eq)
        t["slot_stop"] = Task("slot_stop", (("slot_stop", s.slot_stop_s, 1), ("scan", s.scan_s, 1)), 0.0, man)
        t["case_to_slot"] = Task("case_to_slot", (("case_to_slot", s.case_to_slot_s, 1),), 0.0, man)
        t["putaway_to_decant"] = Task("putaway_to_decant", (
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("fork_floor_setdown", s.fork_floor_setdown_s, 1), ("scan", s.scan_s, 2),
        ), 2 * d["receivingToFace"] / fork, eq)
        t["replen_to_face"] = Task("replen_to_face", (
            ("fork_rack_handling", s.fork_rack_handling_s, 1), ("scan", s.scan_s, 1),
        ), 2 * d["reserveToFace"] / fork + mast, eq)
        t["replen_to_decant"] = Task("replen_to_decant", (
            ("fork_rack_handling", s.fork_rack_handling_s, 1), ("fork_floor_setdown", s.fork_floor_setdown_s, 1), ("scan", s.scan_s, 2),
        ), 2 * d["reserveToFace"] / fork + mast, eq)
        # Decant's planning rate is a design value, allowance and set-up included: no build-up.
        t["decant_case"] = Task("decant_case", (("decant_case", s.decant_case_standard_s, 1),), 0.0, 0.0)
        t["convey"] = Task("convey", (), 0.0, 0.0, machine_s=d["belt"] / ph.conveyor_speed)
        t["palletize_carton"] = Task("palletize_carton", (("carton_to_pallet", s.carton_to_pallet_s, 1),), 0.0, man)
        t["close_and_stage"] = Task("close_and_stage", (
            ("pallet_label", s.pallet_label_s, 1), ("pallet_wrap", s.pallet_wrap_s, 1),
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("fork_floor_setdown", s.fork_floor_setdown_s, 1), ("scan", s.scan_s, 1),
        ), d["sortToStage"] / fork, man)
        t["load_pallet"] = Task("load_pallet", (
            ("fork_floor_pickup", s.fork_floor_pickup_s, 1), ("fork_floor_setdown", s.fork_floor_setdown_s, 1), ("scan", s.scan_s, 1),
        ), 2 * d["stageToDoor"] / fork + _in_trailer_s(s), eq)
        self.tasks = t
        self.door_close_ms = int(cfg.policy.dispatch.door_close_seconds * SECOND_MS)
        self.receipts: dict[str, dict] = {}
        self.trucks: dict[str, dict] = {}
        self.replen_in_hand_ms: int | None = None

    def ms(self, name: str, n: float = 1.0) -> int:
        return int(round(self.tasks[name].standard_s * n * SECOND_MS))

    # -- outbound --------------------------------------------------------------------------

    def staged_by_ms(self, pallets: int) -> int:
        """How long before departure a truck's freight must be staged: every pallet loaded at
        the standard, one loader, and the door shut."""
        return self.ms("load_pallet", pallets) + self.door_close_ms

    def pallets_of(self, truck) -> int:
        """The pallets a truck's freight makes: its orders' cartons by the cube and weight a
        pallet takes (`pallet.py`), as the release plan counts them."""
        return pallet_mod.count(truck_freight(self.ctx, truck))

    def truck_staged_by_ms(self, truck) -> int:
        """A truck's staged-by time before its departure, recorded for the bundle."""
        pallets = self.pallets_of(truck)
        ms = self.staged_by_ms(pallets)
        self.trucks.setdefault(truck.id, {}).update({"pallets": pallets, "stagedByMs": ms})
        return ms

    def downstream_ms(self, pallets: int) -> int:
        """A truck's time from its last pick to its departure: the last carton conveyed and put
        on its pallet, that pallet labelled, wrapped and staged, then the truck loaded and shut."""
        return self.ms("convey") + self.ms("palletize_carton") + self.ms("close_and_stage") + self.staged_by_ms(pallets)

    # -- inbound ---------------------------------------------------------------------------

    def receipt(self, asn) -> dict:
        """A receipt's dock-to-stock time from its trailer on the door: every pallet and lot off
        the trailer and received at the standard, then the last of them stocked where it is
        picked or held: a pallet put away to reserve, a mixed pallet of cases taken round the
        faces or to decant and decanted. ``afterScanMs`` is the part after the last scan."""
        from flows import inbound as inbound_flow

        skus = self.ctx.master.skus
        cases_of = lambda line: -(-line.units_per_pallet // skus[line.sku].units_per_case)  # noqa: E731
        lots = [line for line in asn.lines if line.kind == "CASE"]
        pallets = sum(line.pallets for line in asn.lines if line.kind != "CASE")
        received = (
            self.ms("receive_pallet", pallets) + self.ms("receive_lot", len(lots))
            + self.ms("receive_case", sum(cases_of(line) for line in lots))
        )
        after = self.ms("putaway_pallet") if pallets else 0
        for group in inbound_flow._mixed_pallets(self.ctx, lots) if lots else ():
            n = sum(cases_of(line) for line in group)
            if self.shuttle:
                after = max(after, self.ms("putaway_to_decant") + self.ms("decant_case", n))
            else:
                after = max(after, self.ms("putaway_cases_tour") + self.ms("slot_stop", len(group)) + self.ms("case_to_slot", n))
        out = {"receivedMs": received, "afterScanMs": after, "dockToStockMs": received + after}
        self.receipts[asn.id] = out
        return out

    # -- replenishment ---------------------------------------------------------------------

    def replen_leads(self, plan, *, heads_at) -> list[int]:
        """Each truck's replenishment lead, trucks in departure order: how long before its latest
        release its replenishment must start. Its work is the standard time of the replenishment
        its lines are planned to need, over the crew that does it at its latest release
        (``heads_at(t)``), never less than its longest task, nor than one task. The crew works
        one truck's replenishment at a time, last truck first, each done by its truck's latest
        release and before the next truck's starts: the release plan's own backward pass, so
        where trucks bunch the earlier ones start earlier. The lead adds, once, the task the crew
        has in hand when the truck's work comes to it: a decant station's pallet (a pallet of the
        item range's mean cases at the decant standard) or a reach truck's replenishment (the
        day's mean planned task), since neither is put down for a truck's work. Added to each
        truck's work in the pass instead, it chained: at a shuttle truck's 30 minutes of work
        against 13.5 minutes between departures the first truck's lead was 680 minutes.

        What a truck needs is worked out from the stock at the open, truck by truck in departure
        order: in a building of slots each face its lines empty is refilled to its capacity from
        reserve, one replenishment a face; in a shuttle building each SKU its lines take more of
        than the module holds is decanted, the cases that cover it."""
        master = self.ctx.master
        skus = master.skus
        stock: dict[str, int] = {}
        if self.shuttle:
            from flows import asrs as asrs_flow

            for key, units in master.inventory.items():
                loc, _, sku = key.partition("|")
                if loc == asrs_flow.STORAGE:
                    stock[sku] = stock.get(sku, 0) + units
        else:
            for sku, slot in master.slot_of_sku.items():
                stock[sku] = master.inventory.get(f"{slot.face_id}|{sku}", 0)
        work: list[int] = []
        tasks: list[int] = []
        for p in plan:
            need: dict[str, int] = {}
            for oid in p.truck.order_ids:
                for line in master.orders[oid].lines:
                    if line.pick_type == "EACH":
                        need[line.sku] = need.get(line.sku, 0) + line.qty
            jobs: list[int] = []
            for sku, qty in sorted(need.items()):
                have = stock.get(sku, 0)
                upc = skus[sku].units_per_case
                if self.shuttle:
                    if have < qty:
                        cases = -(-(qty - have) // upc)
                        jobs.append(self.ms("replen_to_decant") + self.ms("decant_case", cases))
                        have += cases * upc
                else:
                    slot = master.slot_of_sku.get(sku)
                    if slot is None:
                        continue
                    if have < qty:
                        cases = max(1, (slot.capacity - have) // upc)
                        jobs.append(self.ms("replen_to_face") + self.ms("slot_stop") + self.ms("case_to_slot", cases))
                        have = max(have, slot.capacity)
                stock[sku] = max(0, have - qty)
            heads = max(1, heads_at(p.latest))
            floor = self.ms("replen_to_decant") + self.ms("decant_case") if self.shuttle else (
                self.ms("replen_to_face") + self.ms("slot_stop") + self.ms("case_to_slot"))
            work.append(max(floor, max(jobs, default=0), math.ceil(sum(jobs) / heads)))
            tasks += jobs
            self.trucks.setdefault(p.truck.id, {})["replenJobs"] = len(jobs)
        if self.shuttle:
            per = sum(sku.cases_per_pallet for sku in skus.values()) / max(1, len(skus))
            in_hand = self.ms("decant_case", per)
        else:
            in_hand = round(sum(tasks) / len(tasks)) if tasks else floor
        self.replen_in_hand_ms = in_hand
        for p, w in zip(plan, work):
            self.trucks[p.truck.id]["replenWorkMs"] = w
        out = [0] * len(plan)
        behind = None
        for i in reversed(range(len(plan))):
            finish = plan[i].latest if behind is None else min(plan[i].latest, behind)
            behind = finish - work[i]
            # The task in hand comes before the truck's work once, when the crew turns to it, not
            # between trucks whose work runs back to back.
            out[i] = plan[i].latest - behind + in_hand
            self.trucks[plan[i].truck.id]["replenLeadMs"] = out[i]
        return out

    def crew_at(self, t: int) -> int:
        """Heads on the replenishment work at ``t``: replenishment drivers, or in a shuttle
        building the decanters, never more than its decant stations."""
        ctx = self.ctx
        roster = config.active().policy.roster
        role, heads = ("DECANTER", roster.decanters) if self.shuttle else ("REPLEN", roster.replen_trucks)
        if ctx.shifts is not None:
            heads = shifts_mod.coverage(ctx.shifts, role, heads, t, cap=heads)
        if self.shuttle:
            heads = min(heads, len(_ids(ctx.fac, ("DECANT_STATION",))))
        return int(heads)

    def to_json(self) -> dict:
        s = self.cfg
        return {
            "allowances": {"equipment": s.equipment_allowance, "manual": s.manual_allowance},
            "distancesM": {k: round(v, 2) for k, v in self.d.items()},
            "tasks": {name: task.to_json() for name, task in self.tasks.items()},
            "replenInHandMs": self.replen_in_hand_ms,
            "receipts": dict(sorted(self.receipts.items())),
            "trucks": dict(sorted(self.trucks.items())),
        }


def truck_freight(ctx, truck) -> list[tuple[float, float]]:
    """A truck's each lines as the plan counts them before any is picked: the shipping cartons
    its orders make at their ordered quantities, each as the cube it takes on a pallet and
    what it weighs. An order is cartonized as its building will cartonize it at release: in
    the order of the pick path where a cart or a robot fills the cartons (`flows/cartpick.py`,
    `flows/amr.py`), and in line order where a shuttle module does (`flows/asrs.py`). A
    building with none of the three has no pick path to order by, and counts in line order."""
    from flows import amr as amr_flow
    from flows import asrs as asrs_flow
    from flows import cartpick as cart_flow
    from flows.outbound import _stops_for

    master, policy = ctx.master, config.active().policy
    by_path = not asrs_flow.on() and (cart_flow.on() or amr_flow.robots_on())
    cartons: list[tuple[float, float]] = []
    for oid in truck.order_ids:
        lines = [line for line in master.orders[oid].lines if line.pick_type == "EACH"]
        if by_path:
            lines = [stop.payload for stop in amr_flow.pick_sequence(ctx, _stops_for(ctx, lines))]
        for carton in asrs_flow.cartonize([(line, line.qty) for line in lines], master.skus, policy.asrs):
            litres, kg = pallet_mod.contents(master.skus, [(line.sku, qty) for line, qty in carton])
            cartons.append((pallet_mod.carton_cube(litres), kg))
    return cartons


def of(ctx) -> Standards | None:
    """The run's standards, made on first use; None when ``policy.standards`` is off."""
    if not on():
        return None
    std = getattr(ctx, "_standards", None)
    if std is None:
        std = Standards(ctx)
        ctx._standards = std
    return std
