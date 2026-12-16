"""Master data and demand — pass 1 of the generator.

Produces the item master, carrier list, labour + equipment roster, slotting assignment,
opening inventory, customer orders, inbound ASNs and outbound loads. Everything is drawn
from one seeded ``numpy.random.Generator`` so the same seed yields the same bundle.

Slotting is the spine: a forward face holds exactly one SKU, and the rack positions
directly above that face hold the same SKU as its replenishment source. That single rule
is what lets the replen flow pick a source without inventing one, and what makes
"reserve is dry" a real state rather than a scripted event.
"""

from __future__ import annotations

import json
import math
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

import config
import slotting
import facility as fac_mod
from facility import Facility, Location

# --------------------------------------------------------------------------------------
# Window
# --------------------------------------------------------------------------------------

#: Fixed calendar day. A literal, never wall-clock — determinism is the whole contract.
_DAY = datetime(2026, 6, 15, tzinfo=timezone.utc)


def _at(hour: float) -> int:
    return int((_DAY.timestamp() + hour * 3600) * 1000)


# The scrubber spans the operating day. Playback opens in the focus window below.
# Pack is the designed bottleneck — four stations working ~1,070 totes is
# close to five hours of work — so the day has to be long enough for that queue to drain
# and the trailers to load on screen. An eight-hour window left a third of the shipping
# happening after the scrubber ran out.
WINDOW_START = _at(6.0)
WINDOW_END = _at(18.0)
#: The 3 h surge window the camera and scrubber open on.
FOCUS_START = _at(9.5)
FOCUS_END = _at(12.5)
#: Express release spikes here; pack becomes the bottleneck.
def SURGE_AT() -> int:
    return WINDOW_START + int(config.active().world.demand.surge_at_hours * 3_600_000)

SERVICE_LEVELS = ("EXPRESS", "STANDARD", "ECONOMY")


CARRIERS = (
    ("CAR-NDX", "Nordex Freight", "NDX"),
    ("CAR-ATL", "Atlas Parcel", "ATL"),
    ("CAR-MER", "Meridian Logistics", "MER"),
    ("CAR-BLT", "Beltline Carriers", "BLT"),
    ("CAR-VPT", "Viaport Express", "VPT"),
)

_ADJ = ("Cobalt", "Harbour", "Summit", "Meadow", "Copper", "Juniper", "Arbor", "Vantage",
        "Pioneer", "Lantern", "Quarry", "Beacon", "Cedar", "Ridgeway", "Falcon", "Onyx")
_NOUN = ("Tumbler", "Kettle", "Bracket", "Cartridge", "Lamp", "Toolkit", "Blender", "Hose",
         "Sensor", "Mixer", "Planter", "Speaker", "Filter", "Valve", "Panel", "Adapter")
_PACKAGING = ("Std", "Retail", "Bulk", "Value", "Pro")


@dataclass
class Sku:
    id: str
    name: str
    dims: tuple[float, float, float]
    weight: float
    velocity: str
    units_per_case: int
    cases_per_pallet: int
    stack_height: int
    pick_unit: str
    #: The network family this item rolls up into; empty when the source states none.
    family: str = ""

    def to_json(self) -> dict:
        out = {
            "id": self.id,
            "name": self.name,
            "dims": [round(v, 3) for v in self.dims],
            "weight": round(self.weight, 2),
            "velocity": self.velocity,
            "unitsPerCase": self.units_per_case,
            "casesPerPallet": self.cases_per_pallet,
            "stackHeight": self.stack_height,
            "pickUnit": self.pick_unit,
        }
        if self.family:
            out["family"] = self.family
        return out


@dataclass
class Resource:
    id: str
    role: str
    equipment: str | None
    home_zone: str
    max_level: int | None

    def to_json(self) -> dict:
        out: dict = {"id": self.id, "role": self.role, "homeZone": self.home_zone}
        if self.equipment:
            out["equipment"] = self.equipment
        if self.max_level is not None:
            out["maxLevel"] = self.max_level
        return out


@dataclass
class OrderLine:
    id: str
    sku: str
    qty: int
    pick_type: str

    def to_json(self) -> dict:
        return {"id": self.id, "sku": self.sku, "qty": self.qty, "pickType": self.pick_type}


@dataclass
class Order:
    id: str
    service: str
    ship_by: int
    lines: list[OrderLine]
    #: On a day with store routes: the store the order is for, its route and the truck it
    #: rides. None on any other day, and then not written.
    store: str | None = None
    route: str | None = None
    truck_id: str | None = None

    def to_json(self) -> dict:
        out = {
            "id": self.id,
            "service": self.service,
            "shipBy": self.ship_by,
            "lines": [line.to_json() for line in self.lines],
        }
        if self.truck_id is not None:
            out["store"] = self.store
            out["route"] = self.route
            out["truckId"] = self.truck_id
        return out


@dataclass
class Truck:
    """One scheduled departure of a store route: the stores it serves and when it leaves.

    Part of the order book, so the same in any building. The trailer and load that carry it are
    the building's, made on the day; their ids are filled in when its trailer is called.
    """

    id: str
    route: str
    carrier: str
    departs: int
    order_ids: list[str]
    spot_at: int = 0
    staged_by: int = 0
    trailer_id: str | None = None
    load_id: str | None = None

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "route": self.route,
            "carrier": self.carrier,
            "departs": self.departs,
            "spotAt": self.spot_at,
            "stagedBy": self.staged_by,
            "orderIds": list(self.order_ids),
            "trailerId": self.trailer_id,
            "loadId": self.load_id,
        }


@dataclass
class Load:
    id: str
    carrier: str
    door_id: str
    cutoff: int
    order_ids: list[str]

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "carrier": self.carrier,
            "doorId": self.door_id,
            "cutoff": self.cutoff,
            "orderIds": self.order_ids,
        }


@dataclass
class Trailer:
    id: str
    carrier: str
    direction: str
    appointment: int
    load_id: str | None = None
    asn_id: str | None = None

    def to_json(self) -> dict:
        out: dict = {
            "id": self.id,
            "carrier": self.carrier,
            "direction": self.direction,
            "appointment": self.appointment,
        }
        if self.load_id:
            out["loadId"] = self.load_id
        if self.asn_id:
            out["asnId"] = self.asn_id
        return out


@dataclass
class AsnLine:
    sku: str
    pallets: int
    units_per_pallet: int
    #: ``PALLET``: whole pallets of the SKU. ``CASE`` (stock on a reorder cycle): one lot of
    #: ``units_per_pallet`` units in whole cases, which comes off the trailer on a mixed pallet
    #: with other SKUs' cases; ``pallets`` is then 1.
    kind: str = "PALLET"

    def to_json(self) -> dict:
        return {
            "sku": self.sku,
            "pallets": self.pallets,
            "unitsPerPallet": self.units_per_pallet,
            "kind": self.kind,
        }


@dataclass
class Asn:
    id: str
    trailer_id: str
    door_id: str
    appointment: int
    lines: list[AsnLine]

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "trailerId": self.trailer_id,
            "appointment": self.appointment,
            "doorId": self.door_id,
            "lines": [line.to_json() for line in self.lines],
        }


@dataclass
class Slot:
    """A forward pick face and the reserve that replenishes it."""

    face_id: str
    face_type: str
    sku: str
    aisle: int
    z: float
    capacity: int
    replen_min: int
    reserve_ids: list[str]


@dataclass
class MasterData:
    skus: dict[str, Sku]
    carriers: list[tuple[str, str, str]]
    resources: dict[str, Resource]
    orders: dict[str, Order]
    loads: dict[str, Load]
    trailers: dict[str, Trailer]
    asns: dict[str, Asn]
    slots: dict[str, Slot] = field(default_factory=dict)
    slot_of_sku: dict[str, Slot] = field(default_factory=dict)
    bulk_of_sku: dict[str, list[str]] = field(default_factory=dict)
    inventory: dict[str, int] = field(default_factory=dict)
    #: order id -> carrier id. Known at planning time; the trailer is not.
    carrier_of_order: dict[str, str] = field(default_factory=dict)
    #: Expected units a day by SKU, where the order book states one (the store book).
    forecast: dict[str, float] = field(default_factory=dict)
    #: What identifies the order book, so two buildings can be shown to have faced the same
    #: one; None for a book drawn over the building's own slots.
    book: dict | None = None
    #: Units on hand as the day opens, by SKU, for a SKU with no pallet in reserve, where the
    #: book states it (the store book). The same in any building.
    book_stock: dict[str, int] = field(default_factory=dict)
    #: A shuttle system's own opening data, as written to the bundle, and the live system
    #: the flow works on; None in a building without one.
    asrs: dict | None = None
    asrs_system: object | None = None
    #: The day's scheduled trucks by id, in departure order, on a day with store routes;
    #: empty on any other day.
    trucks: dict[str, Truck] = field(default_factory=dict)
    #: Each SKU's reorder cycle, where its stock follows one (``world.demand.cycle_stock``):
    #: ``unit`` (``PALLET`` or ``CASE``), ``order`` (units an order brings), ``point`` (the
    #: reorder point, units), ``orders`` (orders that arrive today), and where the building
    #: keeps it, ``min`` and ``max`` of its pick location. Empty on any other day.
    cycle: dict[str, dict] = field(default_factory=dict)

    def inv_key(self, loc_id: str, sku: str) -> str:
        return f"{loc_id}|{sku}"


# --------------------------------------------------------------------------------------
# Item master + roster
# --------------------------------------------------------------------------------------


def build_skus(rng: np.random.Generator, count: int, families: tuple[str, ...] = ()) -> dict[str, Sku]:
    skus: dict[str, Sku] = {}
    # A movers are few and fast; C movers are many and slow. Velocity drives both the
    # demand weighting and, through slotting, which SKUs earn a forward face.
    velocities = rng.choice(("A", "B", "C"), size=count, p=(0.20, 0.30, 0.50))
    for i in range(count):
        sku_id = f"SKU-{i + 1:04d}"
        name = f"{_ADJ[rng.integers(len(_ADJ))]} {_NOUN[rng.integers(len(_NOUN))]} ({_PACKAGING[rng.integers(len(_PACKAGING))]})"
        units_per_case = int(rng.choice((6, 8, 12, 16, 24)))
        ti = int(rng.integers(4, 11))
        hi = int(rng.integers(3, 7))
        skus[sku_id] = Sku(
            id=sku_id,
            name=name,
            dims=(
                float(round(rng.uniform(0.08, 0.45), 3)),
                float(round(rng.uniform(0.08, 0.40), 3)),
                float(round(rng.uniform(0.08, 0.35), 3)),
            ),
            weight=float(round(rng.uniform(0.2, 6.5), 2)),
            velocity=str(velocities[i]),
            units_per_case=units_per_case,
            cases_per_pallet=ti * hi,
            stack_height=int(rng.integers(1, 4)),
            pick_unit="EACH",  # refined by slotting below
            # Round-robin, not drawn: a draw here would shift every random number after
            # it and change a day that has been watched frame by frame.
            family=families[i % len(families)] if families else "",
        )
    return skus


def build_resources() -> dict[str, Resource]:
    """The labour + equipment roster. Vertical reach is what makes equipment legible."""
    resources: dict[str, Resource] = {}

    def add(prefix: str, n: int, role: str, equipment: str | None, zone: str, max_level: int | None):
        for i in range(n):
            rid = f"{prefix}-{i + 1:02d}"
            resources[rid] = Resource(rid, role, equipment, zone, max_level)

    # Headcount is sized so the day's work actually fits the window, and so that PACK is
    # the binding constraint rather than picking. Four pack stations at ~65 s clear about
    # 220 totes/hour. The roster was first cut for rider speed — order pickers move at
    # 2.2 m/s, not walking pace, so a tour spends far less of its cycle travelling — and
    # then again, and halved once more, because the floor simply *looked* overstaffed:
    # fifty-plus powered units in twenty-four aisles reads as congestion however good the
    # utilisation maths is, and a demo is judged on what it looks like. 53 -> 37 -> 24
    # powered units.
    #
    # The gate on every cut is the same one that sized the roster: the day's work still
    # fits the window — zero events after the window end, all 1,200 orders shipped —
    # checked on every regeneration. That is what stops "fewer machines" from quietly
    # becoming "a warehouse that does not finish".
    r = config.active().policy.roster
    add("PK", r.order_pickers, "PICKER", "ORDER_PICKER", "PR", 3)   # each-pick faces
    add("CP", r.case_pickers, "PICKER", "PALLET_JACK", "PR", 0)     # case pick / pallet build
    add("FL", r.bulk_forklifts, "PICKER", "FORKLIFT", "PR", 0)      # full-pallet pulls
    add("RT", r.putaway_trucks, "PUTAWAY", "REACH_TRUCK", "R1", 3)  # directed putaway
    add("RP", r.replen_trucks, "REPLEN", "REACH_TRUCK", "PR", 3)    # reserve -> faces
    add("PA", r.packers, "PACKER", None, "PK", 0)                   # one per station
    add("RC", r.receivers, "RECEIVER", None, "R1", 0)
    add("SH", r.shippers, "SHIPPER", "PALLET_JACK", "SS", 0)        # stands -> staging
    # Loaders are sized by the dock, not the floor: with real fetch cycles a loader owns
    # a trailer for ~45 minutes, and the midday peak docks several at once.
    add("LD", r.loaders, "LOADER", "PALLET_JACK", "SS", 0)
    # Collaborative picking: robots carry the containers through the each-pick
    # aisles, zone pickers pick into them, and inductors load and unload them at pack.
    add("BOT", r.robots, "ROBOT", "AMR", "PR", 0)
    add("ZP", r.zone_pickers, "ZONE_PICKER", None, "PR", 0)
    add("IN", r.inductors, "INDUCTOR", None, "PK", 0)
    add("PZ", r.palletizers, "PALLETIZER", None, "PK", 0)
    # A shuttle module: an operator at each goods-to-person station that is
    # staffed, and the decant operators. And the cart building's cart pickers.
    add("GP", r.gtp_pickers, "GTP_PICKER", None, "AS", 0)
    add("DE", r.decanters, "DECANTER", None, "AS", 0)
    add("CA", r.cart_pickers, "CART_PICKER", "PICK_CART", "PR", 0)
    return resources


# --------------------------------------------------------------------------------------
# Slotting and opening inventory
# --------------------------------------------------------------------------------------


def assign_slots(fac: Facility, skus: dict[str, Sku], rng: np.random.Generator, master: MasterData) -> None:
    """Give every forward face a SKU, and stock the building at the window start.

    Fast movers earn forward faces; the rest of the item master lives in bulk reserve or
    is simply not touched in this window — an item master always exceeds one shift's work.
    """
    # Which faces get filled first is a policy, not a constant — see generator/slotting.py.
    # It is the building's biggest lever and its most visible one: the same item master
    # under `velocity` and under `by_aisle` produces two completely different heat maps.
    policy = slotting.strategy(config.active().policy.slotting)
    each_faces = policy.order([l for l in fac.locations.values() if l.type == "EACH_PICK"])
    case_faces = policy.order([l for l in fac.locations.values() if l.type == "CASE_PICK"])
    bulk_blocks = sorted((loc for loc in fac.locations.values() if loc.type == "BULK_RESERVE"), key=lambda l: l.id)

    ranked = sorted(skus.values(), key=lambda s: ({"A": 0, "B": 1, "C": 2}[s.velocity], s.id))
    cursor = 0

    def take(n: int) -> list[Sku]:
        nonlocal cursor
        chunk = ranked[cursor : cursor + n]
        cursor += n
        return chunk

    for face, sku in zip(each_faces, take(len(each_faces))):
        sku.pick_unit = "EACH"
        _slot_face(face, sku, rng, master, fac)

    for face, sku in zip(case_faces, take(len(case_faces))):
        sku.pick_unit = "CASE"
        _slot_face(face, sku, rng, master, fac)

    # Bulk reserve: full-pallet SKUs, floor-stacked to their own stack height. A block is
    # a floor footprint holding several stacks, so it carries a day of pulls — sizing it to
    # stack_height alone would starve the flow and manufacture short picks.
    for block, sku in zip(bulk_blocks, take(len(bulk_blocks))):
        sku.pick_unit = "PALLET"
        pallets = int(rng.integers(14, 30))
        units = pallets * sku.cases_per_pallet * sku.units_per_case
        master.inventory[master.inv_key(block.id, sku.id)] = units
        master.bulk_of_sku.setdefault(sku.id, []).append(block.id)

    if fac_mod.AMR_MODULE is not None:
        _stock_amr_reserve(fac, skus, master)


def _stock_amr_reserve(fac: Facility, skus: dict[str, Sku], master: MasterData) -> None:
    """Reserve for a robot module's slots: the bay behind first, then overflow.

    A pick bay's slots have the pallet positions of the same bay on the block's reserve side
    behind them, worked from the reserve aisle; the bay's fastest SKUs take those, one pallet
    each. Every other SKU takes a pallet in the reserve-only blocks, nearest the module first
    and fastest first, while positions last; the slowest left over live on what their slot
    holds. Only the A movers had reserve once, and at study volume the B movers ran their
    slots dry: three in four of the robot zone's short picks were a slot with nothing behind it.
    """
    rank = {"A": 0, "B": 1, "C": 2}

    def speed(slot: Slot) -> tuple:
        # Fastest first: by class, and within a class by forecast where the book states one.
        return (rank[skus[slot.sku].velocity], -master.forecast.get(slot.sku, 0.0), slot.face_id)

    by_bay: dict[str, list[Slot]] = {}
    for slot in master.slots.values():
        loc = fac.locations[slot.face_id]
        if loc.type == "EACH_PICK" and fac_mod.in_amr_module(loc.aisle):
            by_bay.setdefault(slot.face_id.rpartition("-S")[0], []).append(slot)

    def stock(slot: Slot, rid: str) -> None:
        sku = skus[slot.sku]
        slot.reserve_ids.append(rid)
        master.inventory[master.inv_key(rid, sku.id)] = sku.cases_per_pallet * sku.units_per_case

    levels = (0, *fac_mod.STORAGE["reserve_levels"])
    #: Whether a slot's SKU is replenished by the pallet. Under the store book that
    #: is the A class and no other, in any building that faces the book.
    by_pallet = (lambda slot: skus[slot.sku].velocity == "A") if master.book is not None else (lambda slot: True)
    unreserved: list[Slot] = []
    unused: list[str] = []
    for bay, slots in sorted(by_bay.items()):
        slots.sort(key=speed)
        aisle, side, face = int(bay[1:3]), bay[3], int(bay[4:6])
        behind = [fac_mod.face_id(aisle, "E" if side == "W" else "W", face, level) for level in levels]
        takers = [slot for slot in slots if by_pallet(slot)]
        for slot, rid in zip(takers, behind):
            stock(slot, rid)
        unreserved += takers[len(behind):]
        unused += behind[len(takers):]
    overflow = [
        l.id for l in sorted(
            (l for l in fac.locations.values() if l.type == "RACK_RESERVE" and l.aisle in fac_mod.RESERVE_AISLES),
            key=lambda l: (-(l.aisle or 0), l.level or 0, l.id),
        )
    ]
    if master.book is None:
        for slot, rid in zip(sorted(unreserved, key=speed), overflow):
            stock(slot, rid)
        return
    if master.cycle:
        _stock_cycle_slots(fac, skus, master, sorted(unreserved, key=speed), [*unused, *overflow])
        return
    _stock_book_slots(fac, skus, master, sorted(unreserved, key=speed), [*unused, *overflow])


def _spare_reserve(fac: Facility) -> list[str]:
    """Rack reserve outside the reserve-only blocks and the module, nearest the west first."""
    return [
        l.id for l in sorted(
            (
                l for l in fac.locations.values()
                if l.type == "RACK_RESERVE" and l.aisle not in fac_mod.RESERVE_AISLES and not fac_mod.in_amr_module(l.aisle)
            ),
            key=lambda l: (l.aisle or 0, l.level or 0, l.id),
        )
    ]


def _stock_cycle_slots(fac: Facility, skus: dict[str, Sku], master: MasterData, unreserved: list[Slot], overflow: list[str]) -> None:
    """Where a building of shelf slots keeps each SKU's stock on its reorder cycle.

    Every SKU's total is the book's (`build_cycle_stock`), the same in any building. A SKU
    bought by the pallet has a reserve position, behind its bay or the next free one, and its
    slot opens between its minimum and its maximum, drawn; what the slot does not hold stands on
    reserve, a pallet's worth a position. Its minimum is a quarter of the slot, as before, but
    never above the SKU's reorder point, so a SKU never opens with its slot under its minimum.
    A SKU bought by the case has no reserve: its cases go straight to the slot when they come,
    so the slot is given room for its reorder point, a day of its forecast and an order on top,
    up to the largest slot the shelving has, and its minimum is the reorder point. It holds the
    SKU's whole stock, which is always between the two.
    """
    d = config.active().world.demand
    taken = {rid for slot in master.slots.values() for rid in slot.reserve_ids}
    free = [rid for rid in [*overflow, *_spare_reserve(fac)] if rid not in taken]
    for slot in unreserved:
        slot.reserve_ids.append(free.pop(0))
    place = np.random.default_rng([config.active().world.seed, zlib.crc32(b"cycle-place")])
    for face_id in sorted(master.slots):
        slot = master.slots[face_id]
        sku = skus[slot.sku]
        case = sku.units_per_case
        cyc = master.cycle[sku.id]
        total = master.book_stock[sku.id]
        point = int(cyc["point"])
        drawn = float(place.random())
        for rid in slot.reserve_ids:
            master.inventory.pop(master.inv_key(rid, sku.id), None)
        if cyc["unit"] == "PALLET":
            slot.replen_min = max(1, min(max(case, slot.capacity // 4), point))
            here = min(total, slot.replen_min + int(drawn * (slot.capacity - slot.replen_min)))
            pallet = sku.cases_per_pallet * case
        else:
            room = point + master.forecast.get(sku.id, 0.0) + cyc["order"]
            slot.capacity = case * min(d.store_shelf_cases, max(slot.capacity // case, math.ceil(room / case)))
            slot.replen_min = max(1, min(point, slot.capacity))
            here = min(total, slot.capacity)
            pallet = max(1, total - here)
        rest, i = total - here, 0
        while rest > 0:
            if i == len(slot.reserve_ids):
                if not free:
                    raise fac_mod.LayoutError(f"the book's stock of {sku.id} needs a reserve position and none is free")
                slot.reserve_ids.append(free.pop(0))
            put = min(rest, pallet)
            master.inventory[master.inv_key(slot.reserve_ids[i], sku.id)] = put
            rest -= put
            i += 1
        master.inventory[master.inv_key(face_id, sku.id)] = here
        cyc["min"], cyc["max"] = slot.replen_min, slot.capacity


def _stock_book_slots(fac: Facility, skus: dict[str, Sku], master: MasterData, unreserved: list[Slot], overflow: list[str]) -> None:
    """Where the store book's stock stands in a building of shelf slots.

    The A class is replenished by the pallet, as it is in any building that faces this book:
    an A slot with no pallet behind its bay takes one in the reserve-only blocks, and when
    those are full in the next rack reserve along. Every other SKU has no pallet anywhere, and
    what the book says is on hand of it stands in its slot, which is given room for it up to
    the largest slot the shelving has. So such a slot runs out when the business's stock
    does, which is the same day in any building, and not because it was sized below it.

    Once every slot without a pallet started the day full of whatever its own size was: the
    two buildings of a comparison then owned different stock of the same SKU, and the 55
    short lines of one against the 20 of the other measured that and nothing else.
    """
    for slot, rid in zip(unreserved, [*overflow, *_spare_reserve(fac)]):
        sku = skus[slot.sku]
        slot.reserve_ids.append(rid)
        master.inventory[master.inv_key(rid, sku.id)] = sku.cases_per_pallet * sku.units_per_case
    largest = config.active().world.demand.store_shelf_cases
    for slot in master.slots.values():
        if slot.reserve_ids:
            continue
        sku = skus[slot.sku]
        case = sku.units_per_case
        on_hand = master.book_stock.get(sku.id, slot.capacity)
        slot.capacity = case * min(largest, max(slot.capacity // case, math.ceil(on_hand / case)))
        master.inventory[master.inv_key(slot.face_id, slot.sku)] = min(on_hand, slot.capacity)


def _slot_face(face: Location, sku: Sku, rng: np.random.Generator, master: MasterData, fac: Facility) -> None:
    case_units = sku.units_per_case
    if face.type == "EACH_PICK" and fac_mod.in_amr_module(face.aisle):
        # A shelf slot, a sixth of a bay wide on one shelf: a few cases, not a pallet face's worth.
        capacity = case_units * int(rng.integers(2, 5))
        if master.forecast:
            # The store book states a forecast, and a slot is sized to it as a
            # slotting engineer would: two days of the SKU, up to the twelve cases a shelf
            # slot holds.
            days = math.ceil(2.0 * master.forecast.get(sku.id, 0.0) / case_units)
            capacity = max(capacity, case_units * min(config.active().world.demand.store_shelf_cases, days))
    elif face.type == "EACH_PICK":
        capacity = case_units * int(rng.integers(4, 9))
    else:
        capacity = case_units * sku.cases_per_pallet // 2

    replen_min = max(case_units, int(capacity * 0.25))
    on_hand = int(rng.integers(int(capacity * 0.55), capacity + 1))

    reserve_ids = [
        rid
        for level in fac_mod.STORAGE["reserve_levels"]
        if (rid := fac_mod.reserve_for_face(face, level)) in fac.locations
    ]

    slot = Slot(
        face_id=face.id,
        face_type=face.type,
        sku=sku.id,
        aisle=face.aisle if face.aisle is not None else -1,
        z=face.pos[2],
        capacity=capacity,
        replen_min=replen_min,
        reserve_ids=reserve_ids,
    )
    master.slots[face.id] = slot
    master.slot_of_sku[sku.id] = slot
    master.inventory[master.inv_key(face.id, sku.id)] = on_hand

    # Reserve above the face holds the same SKU, in whole pallets.
    pallet_units = sku.cases_per_pallet * case_units
    for rid in reserve_ids:
        if rng.random() < 0.82:
            master.inventory[master.inv_key(rid, sku.id)] = pallet_units


# --------------------------------------------------------------------------------------
# Orders
# --------------------------------------------------------------------------------------


def build_orders(
    rng: np.random.Generator,
    master: MasterData,
    skus: dict[str, Sku],
    order_count: int,
) -> dict[str, Order]:
    """Customer demand across the window, with one designed Express surge."""
    sellable = [master.slots[s].sku for s in sorted(master.slots)]
    sellable += sorted(master.bulk_of_sku)

    weights = np.array(
        [{"A": 6.0, "B": 3.0, "C": 1.0}[skus[s].velocity] for s in sellable],
        dtype=float,
    )
    weights /= weights.sum()

    # The same velocity weighting, tilted hard toward case-picked SKUs, for the orders
    # that are drawing cases rather than eaches.
    case_weights = weights * np.array(
        [8.0 if skus[s].pick_unit == "CASE" else 1.0 for s in sellable], dtype=float
    )
    case_weights /= case_weights.sum()

    orders: dict[str, Order] = {}
    span = WINDOW_END - WINDOW_START

    for i in range(order_count):
        oid = f"ORD-{i + 1:05d}"
        service = str(rng.choice(SERVICE_LEVELS, p=config.active().world.demand.service_mix))

        # Release time: uniform across the window, plus a deliberate Express spike at the
        # surge point. This is the demo's money moment and it is created here, in demand,
        # not faked later in the animation.
        d = config.active().world.demand
        if service == "EXPRESS" and rng.random() < d.surge_express_share:
            offset = SURGE_AT() - WINDOW_START + int(
                rng.normal(0, d.surge_spread_minutes * 60_000 / 2.5)
            )
        else:
            offset = int(rng.random() * (config.active().policy.waves.order_cutoff_hours * 3_600_000))
        released = WINDOW_START + int(np.clip(offset, 0, span))

        lead = {
            "EXPRESS": d.lead_hours_express,
            "STANDARD": d.lead_hours_standard,
            "ECONOMY": d.lead_hours_economy,
        }[service]
        ship_by = released + int(lead * 3_600_000)

        line_count = int(np.clip(rng.poisson(1.9) + 1, 1, 9))

        # Roughly a fifth of orders are case-heavy: a retail replenishment order rather
        # than a parcel, drawing several case SKUs so the pallet built for it is a mixed
        # one. Without this almost every order held at most one CASE line — 413 of 3,558 —
        # so 174 of 200 case pallets were a single SKU from a single aisle, and selecting
        # one showed a build path with nothing to show. Randomised, not universal: single
        # -SKU pallets are real too, and a floor where every pallet is mixed is as
        # unconvincing as one where none is.
        if rng.random() < d.case_heavy_share:
            # At least two lines, so the pallet is genuinely mixed — but the same line
            # distribution otherwise. Raising the count as well as the mix lifted total
            # demand past what the forward faces could be replenished to cover, and the
            # conservation guard stopped the build rather than letting a face go negative.
            line_count = max(2, line_count)
            picked = rng.choice(len(sellable), size=line_count, replace=False, p=case_weights)
        else:
            picked = rng.choice(len(sellable), size=line_count, replace=False, p=weights)
        picked_skus = picked

        lines: list[OrderLine] = []
        for k, idx in enumerate(picked_skus):
            sku = skus[sellable[int(idx)]]
            qty, pick_type = _line_quantity(rng, sku)
            lines.append(OrderLine(f"{oid}-L{k + 1}", sku.id, qty, pick_type))

        orders[oid] = Order(oid, service, ship_by, lines)

    return orders


def _line_quantity(rng: np.random.Generator, sku: Sku) -> tuple[int, str]:
    """Quantity and the pick flow it implies."""
    if sku.pick_unit == "PALLET":
        pallets = int(rng.integers(1, 3))
        return pallets * sku.cases_per_pallet * sku.units_per_case, "PALLET"
    if sku.pick_unit == "CASE":
        cases = int(np.clip(rng.poisson(2.0) + 1, 1, 12))
        return cases * sku.units_per_case, "CASE"
    units = int(np.clip(rng.poisson(3.0) + 1, 1, 24))
    return units, "EACH"


# --------------------------------------------------------------------------------------
# Loads, trailers and inbound ASNs
# --------------------------------------------------------------------------------------


#: Unit loads per outbound trailer — the pallet positions in a 53-foot trailer.
def UNITS_PER_TRAILER() -> int:
    return config.active().policy.dispatch.units_per_trailer


def assign_carriers(rng: np.random.Generator, orders: dict[str, Order]) -> dict[str, str]:
    """Which carrier moves each order.

    Carrier is a property of the order and is known at planning time. The *trailer* is not:
    a load is built from what is actually staged when a truck is at the door, so loads and
    outbound trailers are created in pass 2 (see ``generate._dispatch_outbound``).

    Planning loads up front instead makes a trailer wait for its slowest order, which piles
    a whole day of freight onto a staging apron that holds sixty pallets.
    """
    return {oid: CARRIERS[int(rng.integers(len(CARRIERS)))][0] for oid in sorted(orders)}


def build_asns(
    rng: np.random.Generator,
    fac: Facility,
    skus: dict[str, Sku],
    master: MasterData,
    count: int,
) -> tuple[dict[str, Asn], dict[str, Trailer]]:
    """Inbound appointments. Receipts land on SKUs that have a slot, so putaway has a home."""
    doors = sorted(loc.id for loc in fac.locations.values() if loc.type == "DOCK_IN")
    slotted = sorted(master.slot_of_sku)

    asns: dict[str, Asn] = {}
    trailers: dict[str, Trailer] = {}
    for i in range(count):
        asn_id = f"ASN-{i + 1:03d}"
        trailer_id = f"TRL-I-{i + 1:03d}"
        appointment = WINDOW_START + int(rng.uniform(0.4, 6.5) * 3_600_000)
        carrier = CARRIERS[int(rng.integers(len(CARRIERS)))][0]

        lines: list[AsnLine] = []
        for sku_id in rng.choice(slotted, size=int(rng.integers(3, 7)), replace=False):
            sku = skus[str(sku_id)]
            lines.append(
                AsnLine(
                    sku=sku.id,
                    pallets=int(rng.integers(1, 4)),
                    units_per_pallet=sku.cases_per_pallet * sku.units_per_case,
                )
            )

        asns[asn_id] = Asn(asn_id, trailer_id, doors[i % len(doors)], appointment, lines)
        trailers[trailer_id] = Trailer(
            id=trailer_id,
            carrier=carrier,
            direction="IN",
            appointment=appointment,
            asn_id=asn_id,
        )
    return asns, trailers


# --------------------------------------------------------------------------------------
# Entry point for pass 1
# --------------------------------------------------------------------------------------


# --------------------------------------------------------------------------------------
# The store order book and a shuttle system's stock
# --------------------------------------------------------------------------------------


def _store_weights(count: int, a_share: float) -> np.ndarray:
    """Each velocity rank's share of the lines: a damped power law, its exponent solved so
    the fastest fifth of the range takes ``a_share`` of them."""
    ranks = np.arange(count) + 25.0
    fifth = max(1, count // 5)
    lo, hi = 0.0, 3.0
    for _ in range(60):
        s = (lo + hi) / 2
        w = ranks ** -s
        if w[:fifth].sum() / w.sum() < a_share:
            lo = s
        else:
            hi = s
    w = ranks ** -((lo + hi) / 2)
    return w / w.sum()


def unit_litres(sku: Sku) -> float:
    return sku.dims[0] * sku.dims[1] * sku.dims[2] * 1000.0


def build_store_skus(rng: np.random.Generator, count: int, families: tuple[str, ...] = ()) -> tuple[dict[str, Sku], dict[str, float]]:
    """An each-pick range, and each SKU's share of the lines.

    Small items bought by the case: a unit of a tenth of a litre to a few litres, a case of
    six to twenty-four, a pallet of sixteen to sixty-four cases. The fastest fifth is class
    A, the next three tenths B, the rest C. All assumed; a site's item master replaces it.
    """
    d = config.active().world.demand
    weights = _store_weights(count, d.store_a_share)
    rank_of = rng.permutation(count)
    skus: dict[str, Sku] = {}
    share: dict[str, float] = {}
    for i in range(count):
        sku_id = f"SKU-{i + 1:04d}"
        rank = int(rank_of[i])
        litres = float(np.clip(rng.lognormal(math.log(0.8), 0.7), 0.08, 4.5))
        ratio = sorted((float(r) for r in rng.uniform(0.6, 1.6, size=3)), reverse=True)
        scale = (litres / 1000.0 / (ratio[0] * ratio[1] * ratio[2])) ** (1.0 / 3.0)
        name = f"{_ADJ[rng.integers(len(_ADJ))]} {_NOUN[rng.integers(len(_NOUN))]} ({_PACKAGING[rng.integers(len(_PACKAGING))]})"
        skus[sku_id] = Sku(
            id=sku_id,
            name=name,
            dims=tuple(float(round(r * scale, 3)) for r in ratio),
            weight=float(round(float(np.clip(litres * rng.uniform(0.3, 1.1), 0.03, 5.0)), 2)),
            velocity="A" if rank < count // 5 else "B" if rank < count // 2 else "C",
            units_per_case=int(rng.choice((6, 8, 12, 24))),
            cases_per_pallet=int(rng.integers(4, 9)) * int(rng.integers(4, 9)),
            stack_height=1,
            pick_unit="EACH",
            family=families[i % len(families)] if families else "",
        )
        share[sku_id] = float(weights[rank])
    return skus, share


def build_store_orders(rng: np.random.Generator, skus: dict[str, Sku], share: dict[str, float], order_count: int) -> dict[str, Order]:
    """Store replenishment orders: many lines an order, every line eaches, drawn over the
    whole range by line share. Released over the day as the standard book's are, with the
    same service levels and the same Express surge."""
    d = config.active().world.demand
    ids = sorted(skus)
    p = np.array([share[s] for s in ids], dtype=float)
    p /= p.sum()
    span = WINDOW_END - WINDOW_START
    orders: dict[str, Order] = {}
    for i in range(order_count):
        oid = f"ORD-{i + 1:05d}"
        if d.routes:
            # A store's order has no service level and no release time of its own: it is known
            # as the day opens and is due when its truck leaves (`assign_trucks`). The level is
            # a label the bundle's contract requires, the same on every order.
            service, released, lead = "STANDARD", WINDOW_START, 0.0
        else:
            service = str(rng.choice(SERVICE_LEVELS, p=d.service_mix))
            if service == "EXPRESS" and rng.random() < d.surge_express_share:
                offset = SURGE_AT() - WINDOW_START + int(rng.normal(0, d.surge_spread_minutes * 60_000 / 2.5))
            else:
                offset = int(rng.random() * (config.active().policy.waves.order_cutoff_hours * 3_600_000))
            released = WINDOW_START + int(np.clip(offset, 0, span))
            lead = {"EXPRESS": d.lead_hours_express, "STANDARD": d.lead_hours_standard, "ECONOMY": d.lead_hours_economy}[service]
        count = int(np.clip(round(rng.normal(d.store_lines_mean, d.store_lines_mean * 0.3)), 6, min(len(ids), 120)))
        picked = rng.choice(len(ids), size=count, replace=False, p=p)
        lines = [
            OrderLine(f"{oid}-L{k + 1}", ids[int(idx)], int(np.clip(rng.poisson(max(0.0, d.store_units_mean - 1.0)) + 1, 1, 12)), "EACH")
            for k, idx in enumerate(picked)
        ]
        orders[oid] = Order(oid, service, released + int(lead * 3_600_000), lines)
    return orders


def departures() -> list[tuple[str, str, int]]:
    """The day's scheduled truck departures on a day with store routes, in departure order:
    (truck id, route id, when it leaves). Evenly spaced from the first departure to the last,
    to the minute, and dealt to the routes in turn, so each route's trucks are evenly apart and
    the routes are staggered. 5 routes of 8 from 09:00 to 17:45 leave every 13.5 minutes, each
    route about every 67 minutes."""
    d = config.active().world.demand
    n = d.routes * d.departures_per_route
    first = int(d.first_departure_hours * 60)
    last = int(d.last_departure_hours * 60)
    out = []
    for i in range(n):
        minute = first + round((last - first) * i / max(1, n - 1))
        route = i % d.routes
        out.append((f"TRK-{route + 1}-{i // d.routes + 1:02d}", f"RTE-{route + 1}", WINDOW_START + minute * 60_000))
    return out


def assign_trucks(rng: np.random.Generator, orders: dict[str, Order]) -> tuple[dict[str, Truck], dict[str, str]]:
    """Each order a store, each store a route and a truck, and each order due when its truck
    leaves. The orders are shuffled and dealt to the day's trucks in departure order, so every
    truck takes the same number of stores, give or take one: 360 orders on 40 trucks is 9
    stores a truck. A route is served by one carrier, whose destination lane, staging lanes and
    doors it uses. Returns the trucks and each order's carrier."""
    plan = departures()
    route_carrier = {f"RTE-{r + 1}": CARRIERS[r][0] for r in range(config.active().world.demand.routes)}
    trucks = {
        tid: Truck(id=tid, route=route, carrier=route_carrier[route], departs=at, order_ids=[])
        for tid, route, at in plan
    }
    ids = sorted(orders)
    store = {oid: f"STORE-{i + 1:03d}" for i, oid in enumerate(ids)}
    for k, i in enumerate(rng.permutation(len(ids))):
        oid = ids[int(i)]
        truck = trucks[plan[k % len(plan)][0]]
        order = orders[oid]
        order.store, order.route, order.truck_id, order.ship_by = store[oid], truck.route, truck.id, truck.departs
        truck.order_ids.append(oid)
    for truck in trucks.values():
        truck.order_ids.sort()
    return trucks, {oid: route_carrier[orders[oid].route] for oid in ids}


def build_store_stock(skus: dict[str, Sku], seed: int) -> dict[str, int]:
    """What is on hand of each SKU as the day opens, where it has no pallet in reserve.

    On a random stream of its own, seeded from the day's seed and nothing else, so it is the
    same in any building: what a building can run out of is the business's stock, and a
    comparison of two buildings must not be a comparison of two stock rooms. A fast or a
    medium SKU holds part of a pallet to a pallet and a half; a slow one is bought by the case
    and holds a few. In whole cases. A SKU that does have a pallet in reserve stands at
    whatever its pick medium holds, and this number is not read for it. All assumed.
    """
    d = config.active().world.demand
    rng = np.random.default_rng([seed, zlib.crc32(b"store-stock")])
    stock: dict[str, int] = {}
    for sku_id in sorted(skus):
        sku = skus[sku_id]
        case = sku.units_per_case
        # Both drawn for every SKU, so one SKU changing class moves no other SKU's stock.
        share = float(rng.uniform(*d.store_stock_pallets))
        cases = int(rng.integers(d.store_stock_cases[0], d.store_stock_cases[1] + 1))
        units = cases * case if sku.velocity == "C" else share * sku.cases_per_pallet * case
        stock[sku_id] = max(case, int(math.ceil(units / case)) * case)
    return stock


def build_cycle_stock(skus: dict[str, Sku], forecast: dict[str, float], seed: int) -> tuple[dict[str, int], dict[str, dict]]:
    """Every SKU's stock as the day opens, and its reorder cycle, where stock follows one.

    A SKU of a class bought by the pallet orders one pallet at a time; any other orders whole
    cases covering ``case_order_days`` of its forecast, at least one. It reorders when its stock
    falls to its reorder point, ``safety_days`` of its forecast (``pallet_safety_days`` for a SKU
    bought by the pallet), and the order arrives the day
    its stock passes that point. As the day opens a SKU stands at a point drawn evenly over its
    cycle: the reorder point plus a share of an order. Over the day it is expected to sell its
    forecast, so an order whose point lies within that is received today: on average a day takes
    in what it sells, SKU by SKU, as a building that runs every day does (Little's law, inbound
    11). On a random stream of its own, seeded from the day's seed, so the same in any building.
    """
    d = config.active().world.demand
    rng = np.random.default_rng([seed, zlib.crc32(b"store-cycle")])
    stock: dict[str, int] = {}
    cycle: dict[str, dict] = {}
    for sku_id in sorted(skus):
        sku = skus[sku_id]
        case = sku.units_per_case
        f = forecast.get(sku_id, 0.0)
        drawn = float(rng.random())
        if sku.velocity in d.pallet_classes:
            unit, order, safety = "PALLET", sku.cases_per_pallet * case, d.pallet_safety_days
        else:
            unit, order, safety = "CASE", case * max(1, math.ceil(d.case_order_days * f / case)), d.safety_days
        point = safety * f
        stock[sku_id] = max(1, int(math.ceil(point + drawn * order)))
        orders = max(0, math.ceil((f - drawn * order) / order)) if f > drawn * order else 0
        cycle[sku_id] = {"unit": unit, "order": order, "point": round(point, 3), "orders": orders}
    return stock, cycle


def build_cycle_asns(fac: Facility, skus: dict[str, Sku], master: MasterData, seed: int) -> tuple[dict[str, Asn], dict[str, Trailer]]:
    """The day's inbound trucks, where stock follows a reorder cycle: one truck an appointment,
    each carrying what its vendor's SKUs have on order for today (`build_cycle_stock`). A SKU's
    vendor is drawn once on a stream of the book's, so the same truck brings it in any building.
    A pallet class comes as whole pallets, any other as a lot of whole cases."""
    d = config.active().world.demand
    rng = np.random.default_rng([seed, zlib.crc32(b"store-inbound")])
    n = int(round((d.inbound_last_hours - d.inbound_first_hours) * 60 / d.inbound_slot_minutes)) + 1
    ids = sorted(skus)
    vendor = rng.integers(n, size=len(ids))
    carrier = rng.integers(len(CARRIERS), size=n)
    doors = sorted(loc.id for loc in fac.locations.values() if loc.type == "DOCK_IN")
    lines_of: list[list[AsnLine]] = [[] for _ in range(n)]
    for sku_id, v in zip(ids, vendor):
        cyc = master.cycle[sku_id]
        if cyc["orders"] <= 0:
            continue
        if cyc["unit"] == "PALLET":
            lines_of[int(v)].append(AsnLine(sku_id, cyc["orders"], cyc["order"], "PALLET"))
        else:
            lines_of[int(v)].append(AsnLine(sku_id, 1, cyc["orders"] * cyc["order"], "CASE"))
    asns: dict[str, Asn] = {}
    trailers: dict[str, Trailer] = {}
    for i, lines in enumerate(lines_of):
        if not lines:
            continue
        asn_id, trailer_id = f"ASN-{i + 1:03d}", f"TRL-I-{i + 1:03d}"
        appointment = WINDOW_START + int((d.inbound_first_hours * 60 + i * d.inbound_slot_minutes) * 60_000)
        asns[asn_id] = Asn(asn_id, trailer_id, doors[i % len(doors)], appointment, lines)
        trailers[trailer_id] = Trailer(id=trailer_id, carrier=CARRIERS[int(carrier[i])][0], direction="IN", appointment=appointment, asn_id=asn_id)
    return asns, trailers


def book_digest(
    skus: dict[str, Sku], orders: dict[str, Order], carriers: dict[str, str], stock: dict[str, int],
    trucks: dict[str, Truck] | None = None, inbound: dict[str, Asn] | None = None,
) -> str:
    """What two bundles must share to have faced the same day: every item, every order and
    line, every order's carrier, and what the book says is on hand. On a day with store routes,
    also every order's store and every truck: its route, carrier, departure and stores. Where
    stock follows a reorder cycle, also every inbound truck: its appointment and what it brings."""
    import hashlib

    book = {
        "skus": [[s.id, list(s.dims), s.weight, s.units_per_case, s.cases_per_pallet] for s in skus.values()],
        "orders": [
            [o.id, o.service, o.ship_by, carriers.get(o.id), [[l.sku, l.qty] for l in o.lines]]
            + ([o.store, o.route, o.truck_id] if trucks else [])
            for o in orders.values()
        ],
        "stock": [[s, stock[s]] for s in sorted(stock)],
    }
    if trucks:
        book["trucks"] = [[t.id, t.route, t.carrier, t.departs, list(t.order_ids)] for t in trucks.values()]
    if inbound:
        book["inbound"] = [
            [a.id, a.appointment, [[l.sku, l.pallets, l.units_per_pallet, l.kind] for l in a.lines]]
            for a in inbound.values()
        ]
    blob = json.dumps(book, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _reserve_positions(fac: Facility) -> list[Location]:
    """The reserve-only blocks' pallet positions, nearest a module first."""
    return sorted(
        (l for l in fac.locations.values() if l.type == "RACK_RESERVE" and l.aisle in fac_mod.RESERVE_AISLES),
        key=lambda l: (-(l.aisle or 0), l.level or 0, l.id),
    )


def tote_units(sku: Sku) -> int:
    """Units of a SKU a tote holds, by its usable volume and its payload: whole cases, or, for a
    SKU not one of whose cases fits, the units that do, as the decant operator splits the case.

    Given one whole case a tote regardless, 2,632 of 28,619 stock totes on one order book held
    more than the tote can, the worst 24 units of 4.5 litres: 108.6 litres in a 44-litre tote.
    """
    cfg = config.active().policy.asrs
    by_cube = cfg.tote_litres / max(0.01, unit_litres(sku))
    by_weight = cfg.tote_kg / max(0.01, sku.weight)
    fits = min(by_cube, by_weight)
    cases = int(fits // sku.units_per_case)
    if cases >= 1:
        return cases * sku.units_per_case
    return max(1, int(fits))


def _stock_asrs(fac: Facility, skus: dict[str, Sku], rng: np.random.Generator, master: MasterData) -> None:
    """A shuttle system's opening stock, and the reserve behind it.

    Everything on hand for a SKU stands in the system, as it does where whole pallets are
    decanted at receipt. The fastest SKUs, as many as the reserve blocks have positions, have
    a pallet in reserve and stand in the system at their trigger level plus part of a pallet,
    which is where a SKU replenished by the pallet is found on any morning. Every other SKU
    holds what the book says is on hand of it (`build_store_stock`), the same as it would in
    any other building. Stock is the world; where each tote stands is the slotting rule in
    force.
    """
    import asrs_system

    cfg = config.active().policy.asrs
    plan = fac_mod.ASRS_MODULE["plan"]
    ranked = sorted(skus.values(), key=lambda s: (-master.forecast[s.id], s.id))
    reserve = _reserve_positions(fac)
    holding: list[tuple[Sku, int, int]] = []
    for n, sku in enumerate(ranked):
        case = sku.units_per_case
        pallet = sku.cases_per_pallet * case
        if master.cycle:
            units = _cycle_module_units(master, sku, reserve[n].id if n < len(reserve) else None, cfg.trigger_days)
            holding.append((sku, units, tote_units(sku)))
            master.inventory[master.inv_key(fac_mod.ASRS_STORAGE_ID, sku.id)] = units
            continue
        if n < len(reserve):
            units = master.forecast[sku.id] + float(rng.random()) * pallet
            master.inventory[master.inv_key(reserve[n].id, sku.id)] = pallet
            master.slot_of_sku[sku.id] = Slot(
                face_id=fac_mod.ASRS_STORAGE_ID, face_type="ASRS", sku=sku.id, aisle=-1, z=0.0,
                capacity=pallet, replen_min=int(round(master.forecast[sku.id])), reserve_ids=[reserve[n].id],
            )
        else:
            units = master.book_stock[sku.id]
        units = max(case, int(math.ceil(units / case)) * case)
        holding.append((sku, units, tote_units(sku)))
        master.inventory[master.inv_key(fac_mod.ASRS_STORAGE_ID, sku.id)] = units

    # Split each SKU's stock into totes. A slow SKU whose stock fills a quarter or a half of
    # a tote shares one, where the system runs compartments.
    loads: list[tuple[list[str], list[int], int, int]] = []
    shared: dict[int, list[tuple[Sku, int, int]]] = {2: [], 4: []}
    for sku, units, per_tote in holding:
        div = 1
        if cfg.compartments and sku.velocity == "C":
            div = 4 if units <= per_tote // 4 else 2 if units <= per_tote // 2 else 1
        if div > 1:
            shared[div].append((sku, units, per_tote))
            continue
        left = units
        while left > 0:
            loads.append(([sku.id], [min(per_tote, left)], 1, per_tote))
            left -= per_tote
    for div, group in shared.items():
        for i in range(0, len(group), div):
            part = group[i:i + div]
            full = max(1, int(sum(per // div for _, _, per in part) / len(part)))
            loads.append(([s.id for s, _, _ in part], [u for _, u, _ in part], div, full))

    # Each SKU's place in velocity order as a share of the totes: where velocity slotting
    # aims its totes.
    totes_of: dict[str, int] = {}
    for sku_ids, _, _, _ in loads:
        if sku_ids:
            totes_of[sku_ids[0]] = totes_of.get(sku_ids[0], 0) + 1
    total, before, rank = sum(totes_of.values()), 0, {}
    for sku in ranked:
        rank[sku.id] = before / max(1, total)
        before += totes_of.get(sku.id, 0)
    system = asrs_system.AsrsSystem(
        plan=plan, cfg=cfg, rank=rank, cls={s.id: "ABC".index(s.velocity) for s in skus.values()},
        seed=config.active().world.seed,
    )
    if len(loads) > system.capacity():
        raise fac_mod.LayoutError(f"the range's stock fills {len(loads)} totes; the system holds {system.capacity()}")
    # Empty totes stand in the system too: what decant fills. Enough for a morning's pallets
    # before the stations' own empties start to come round.
    loads += [([], [], 1, 1)] * cfg.opening_empty_totes
    system.fill = len(loads) / system.capacity()
    order = np.arange(len(loads)) if cfg.slotting == "velocity" else system.rng.permutation(len(loads))
    none_inbound = [0] * plan["aisles"]
    for i in order:
        sku_ids, qty, div, full = loads[int(i)]
        tote = system.new_tote(sku_ids, qty, div, full)
        aisle = system.aisle_for(tote, none_inbound)
        index = None if aisle is None else system.choose(tote, aisle)
        if index is None:
            raise fac_mod.LayoutError(
                f"the range's stock and {cfg.opening_empty_totes} empty totes fill {len(loads)} totes; the system holds "
                f"{system.capacity()} and keeps a free front position on every level for set-asides"
            )
        system.put(tote, index)
    system.opened = True
    master.asrs_system = system
    master.asrs = {"storage": fac_mod.ASRS_STORAGE_ID, "totes": system.snapshot()}


def _cycle_module_units(master: MasterData, sku: Sku, position: str | None, trigger_days: float) -> int:
    """Where a shuttle building keeps a SKU's stock on its reorder cycle, and what stands in
    the module (`_stock_asrs`). The total is the book's (`build_cycle_stock`).

    A SKU bought by the pallet keeps its own reserve position, which the module is decanted
    from a whole pallet at a time when its stock falls under its trigger: the module's minimum
    is the trigger and its maximum the trigger and a pallet. What would take the module over
    that stands on reserve in whole pallets, and the rest is in the module. A SKU bought by the
    case is decanted at receipt and keeps everything in the module, between its reorder point
    and that and an order.
    """
    cyc = master.cycle[sku.id]
    total = master.book_stock[sku.id]
    if cyc["unit"] != "PALLET":
        cyc["min"], cyc["max"] = int(math.floor(cyc["point"])), int(math.ceil(cyc["point"] + cyc["order"]))
        return total
    pallet = cyc["order"]
    trigger = int(round(trigger_days * master.forecast.get(sku.id, 0.0)))
    whole = max(0, (total - trigger) // pallet)
    if whole and position is None:
        raise fac_mod.LayoutError(f"{sku.id} holds {whole} pallets in reserve and has no reserve position")
    if whole > 1:
        raise fac_mod.LayoutError(f"{sku.id} holds {whole} pallets in reserve and a position takes one")
    if whole:
        master.inventory[master.inv_key(position, sku.id)] = pallet
    master.slot_of_sku[sku.id] = Slot(
        face_id=fac_mod.ASRS_STORAGE_ID, face_type="ASRS", sku=sku.id, aisle=-1, z=0.0,
        capacity=pallet, replen_min=trigger, reserve_ids=[position] if position else [],
    )
    cyc["min"], cyc["max"] = trigger, trigger + pallet
    return total - whole * pallet


def _build_store_master(rng: np.random.Generator, fac: Facility, *, sku_count: int, order_count: int, asn_count: int) -> MasterData:
    """A day of the store book.

    The item range, the orders and their carriers come from a random stream of their own,
    seeded from the day's seed and nothing else, so the same seed draws the same book in any
    building. Slots, stock and receipts are the building's, and come from the day's stream.
    """
    cfg = config.active()
    book = np.random.default_rng([cfg.world.seed, zlib.crc32(b"store-book")])
    skus, share = build_store_skus(book, sku_count, cfg.world.families)
    master = MasterData(
        skus=skus, carriers=list(CARRIERS), resources=build_resources(),
        orders={}, loads={}, trailers={}, asns={},
    )
    master.orders = build_store_orders(book, skus, share, order_count)
    d = cfg.world.demand
    if d.routes:
        master.trucks, master.carrier_of_order = assign_trucks(book, master.orders)
    else:
        master.carrier_of_order = assign_carriers(book, master.orders)
    lines = sum(len(o.lines) for o in master.orders.values())
    units = sum(l.qty for o in master.orders.values() for l in o.lines)
    master.forecast = {s: order_count * d.store_lines_mean * w * d.store_units_mean for s, w in share.items()}
    master.book_stock = build_store_stock(skus, cfg.world.seed)
    inbound = None
    if d.cycle_stock:
        # Stock on a reorder cycle, and the day's inbound with it, are the book's.
        master.book_stock, master.cycle = build_cycle_stock(skus, master.forecast, cfg.world.seed)
        inbound, in_trailers = build_cycle_asns(fac, skus, master, cfg.world.seed)
    master.book = {
        "kind": "store",
        "digest": book_digest(skus, master.orders, master.carrier_of_order, master.book_stock, master.trucks, inbound),
        "orders": order_count, "lines": lines, "units": units,
    }
    if master.trucks:
        master.book.update(routes=d.routes, trucks=len(master.trucks), stores=len(master.orders))
    if fac_mod.ASRS_MODULE is not None:
        _stock_asrs(fac, skus, rng, master)
    else:
        assign_slots(fac, skus, rng, master)
        unslotted = sorted(set(skus) - set(master.slot_of_sku))
        if unslotted:
            raise fac_mod.LayoutError(
                f"the store book has {len(skus)} SKUs and this building slots {len(master.slot_of_sku)}: "
                f"{unslotted[0]} and {len(unslotted) - 1} more have no pick face"
            )
    if inbound is None:
        inbound, in_trailers = build_asns(rng, fac, skus, master, asn_count)
    master.asns = inbound
    master.trailers = dict(in_trailers)
    return master


def build_master(
    rng: np.random.Generator,
    fac: Facility,
    *,
    sku_count: int = 800,
    order_count: int = 1200,
    asn_count: int = 10,
) -> MasterData:
    if config.active().world.demand.book == "store":
        return _build_store_master(rng, fac, sku_count=sku_count, order_count=order_count, asn_count=asn_count)
    if fac_mod.ASRS_MODULE is not None:
        raise fac_mod.LayoutError("a shuttle module is picked from the store order book: set world.demand.book to 'store'")
    skus = build_skus(rng, sku_count, config.active().world.families)
    master = MasterData(
        skus=skus,
        carriers=list(CARRIERS),
        resources=build_resources(),
        orders={},
        loads={},
        trailers={},
        asns={},
    )
    assign_slots(fac, skus, rng, master)
    master.orders = build_orders(rng, master, skus, order_count)

    master.carrier_of_order = assign_carriers(rng, master.orders)
    asns, in_trailers = build_asns(rng, fac, skus, master, asn_count)
    master.asns = asns
    # Outbound loads and trailers are created during fulfilment, from staged freight.
    master.loads = {}
    master.trailers = dict(in_trailers)
    return master
