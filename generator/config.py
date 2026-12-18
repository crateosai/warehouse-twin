"""Simulation configuration, split into the world and the policy that answers it.

This exists because the generator is becoming a product rather than a demo: the same
engine must eventually ingest other buildings, other rosters, other operating policies,
and finally live enterprise data. That future arrives through configuration, not through
editing module constants — so the constants live here, get types and validation, and can
be overlaid from JSON.

**The split is load-bearing, not cosmetic.** The point of a twin is the counterfactual:
run the same day twice under different policy and compare. That comparison is only honest
if the *day* is identical, so the tree names which is which:

* ``WorldConfig`` — the day the building is given. Order book shape and volume, the SKU
  range, inbound arrivals, and the seed that draws them. Two scenarios are comparable only
  if their worlds are identical, and ``load_scenario`` refuses to vary them at all.
* ``PolicyConfig`` — how the operation chooses to answer that day: roster, wave cadence,
  slotting, pick methodology, sequencing, dispatch policy, service times, and the fleet's
  physical capability. This is what a scenario varies.

Physics sits under policy on purpose. "What if the fleet were faster" is a question about
a decision someone can make — buying different trucks — not about the day that arrived.
Its numbers are written into ``meta.params`` as provenance; nothing in the app reads
that block.

A ``Scenario`` is a named policy overlay plus a list of disruptions. Disruptions are the
second kind of variant: not "what if we ran it differently" but "what if it went wrong".
Both are diffs against the same world, which is why they share one mechanism.

Layout geometry stays in ``facility.py`` and travels in ``meta.layout``.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------------------
# The world — the day the building is given
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DemandConfig:
    """Order-book shape. The Express surge is the demo's designed money moment."""

    service_mix: tuple[float, float, float] = (0.20, 0.50, 0.30)
    surge_at_hours: float = 4.75
    surge_spread_minutes: float = 45.0
    surge_express_share: float = 0.42
    case_heavy_share: float = 0.2
    lead_hours_express: float = 1.25
    lead_hours_standard: float = 2.5
    lead_hours_economy: float = 4.0
    #: Which order book. ``parcel`` is the standard day's: a few lines an order,
    #: drawn over the SKUs the building slotted. ``store`` is store replenishment for an
    #: each-pick module: many lines an order, every line eaches, drawn over the item range by
    #: its own random stream, so two different buildings can face the same orders.
    book: str = "parcel"
    #: The store book's shape, all assumed: mean lines an order, mean units a line, and how
    #: much of the picking the fastest fifth of the SKUs takes.
    store_lines_mean: float = 42.0
    store_units_mean: float = 2.6
    store_a_share: float = 0.6
    #: What the store book says is on hand, as the day opens, of a SKU with no pallet in
    #: reserve: a fast or medium SKU holds this share of a pallet, a slow one is bought by the
    #: case and holds this many. The book's and not the building's, so two buildings that face
    #: the same orders can run out of the same stock. Assumed.
    store_stock_pallets: tuple[float, float] = (0.4, 1.5)
    store_stock_cases: tuple[int, int] = (1, 4)
    #: Cases the largest shelf slot of a pick module holds.
    store_shelf_cases: int = 12
    #: Store routes (the study's new day). Zero is the book as it was: each order draws a
    #: service level and a release time, and a carrier at random. Above zero, each order is one
    #: store's order for the day, every store sits on one of this many routes, each route is
    #: served by one carrier and sorted to one destination lane, and the day's trucks leave on a
    #: schedule: ``departures_per_route`` a route, the first at ``first_departure_hours`` and
    #: the last at ``last_departure_hours`` into the window, evenly spaced and dealt to the
    #: routes in turn. An order is due when its truck leaves, and every order is known as the
    #: window opens. The store book only. All assumed: 5 routes of 8 trucks from 09:00 to 17:45
    #: is the study's design.
    routes: int = 0
    departures_per_route: int = 8
    first_departure_hours: float = 3.0
    last_departure_hours: float = 11.75
    #: Stock on a reorder cycle, a building that runs every day (the study's new day). False is
    #: the book as it was: a fast SKU holds part of a pallet in its pick medium and a whole one in
    #: reserve, a slower one what ``store_stock_*`` says, and the day's receipts are
    #: ``world.inbound_asns`` drawn at random. True, the store book only: every SKU is bought in
    #: an order quantity, a whole pallet for a class in ``pallet_classes`` and whole cases
    #: covering ``case_order_days`` of its forecast for any other, and reordered when its stock
    #: falls to ``safety_days`` of its forecast (``pallet_safety_days`` for a pallet class). A
    #: case-bought SKU sells a few units a day in lines of about as many, so a day's sales can be
    #: several days' forecast; the study holds 3 days of it, and 1 for a pallet class, which sells
    #: steadily. As the day opens each SKU stands at a point on
    #: that cycle drawn on the book's own stream, the same in any building, and an order whose
    #: point it passes during the day arrives today. Receipts come on one truck an appointment,
    #: every ``inbound_slot_minutes`` from ``inbound_first_hours`` to ``inbound_last_hours``
    #: into the window, a SKU always on the same vendor's truck. A pallet class arrives as full
    #: pallets; any other as cases, on mixed pallets of up to ``case_pallet_cases`` cases. The
    #: study's design is 30-minute appointments from 06:00 to 14:00, fast movers as pallets and
    #: slow movers as cases; the classes, the days, the vendor's truck and the mixed pallet's
    #: size are assumed.
    cycle_stock: bool = False
    pallet_classes: str = "A"
    safety_days: float = 1.0
    pallet_safety_days: float = 1.0
    case_order_days: float = 7.0
    inbound_first_hours: float = 0.0
    inbound_last_hours: float = 7.5
    inbound_slot_minutes: float = 30.0
    case_pallet_cases: int = 40

    def __post_init__(self) -> None:
        if self.book not in ("parcel", "store"):
            raise ConfigError(f"unknown order book '{self.book}' (known: parcel, store)")
        if self.routes < 0:
            raise ConfigError("routes is a count of store routes, zero for none")
        if self.routes and self.book != "store":
            raise ConfigError("store routes need the store book: set world.demand.book to 'store'")
        if self.routes > 5:
            raise ConfigError("a route is served by one of the five carriers: at most 5 routes")
        if self.routes and self.departures_per_route < 1:
            raise ConfigError("a route has at least one departure")
        if self.routes and not 0 <= self.first_departure_hours <= self.last_departure_hours:
            raise ConfigError("the first departure is no earlier than the window opens and no later than the last")
        lo, hi = self.store_stock_pallets
        if not 0 < lo <= hi:
            raise ConfigError("store_stock_pallets is a low and a high share of a pallet, low first")
        lo, hi = self.store_stock_cases
        if not 1 <= lo <= hi:
            raise ConfigError("store_stock_cases is a low and a high count of cases, at least one")
        if self.store_shelf_cases < 1:
            raise ConfigError("a shelf slot holds at least one case")
        if self.cycle_stock and self.book != "store":
            raise ConfigError("stock on a reorder cycle needs the store book's forecast: set world.demand.book to 'store'")
        if not set(self.pallet_classes) <= set("ABC"):
            raise ConfigError("pallet_classes names velocity classes, from A, B and C")
        if self.safety_days < 0 or self.pallet_safety_days < 0 or self.case_order_days <= 0:
            raise ConfigError("safety_days and pallet_safety_days are never negative and case_order_days is above zero")
        if self.cycle_stock and not 0 <= self.inbound_first_hours <= self.inbound_last_hours:
            raise ConfigError("the first inbound appointment is no earlier than the window opens and no later than the last")
        if self.inbound_slot_minutes <= 0 or self.case_pallet_cases < 1:
            raise ConfigError("inbound_slot_minutes is above zero and a mixed pallet holds at least one case")


@dataclass(frozen=True)
class WorldConfig:
    """What the day *is*. Never varied between the two sides of a comparison."""

    demand: DemandConfig = field(default_factory=DemandConfig)
    orders: int = 1200
    skus: int = 800
    inbound_asns: int = 10
    seed: int = 42
    #: The network families the items roll up into. Assigned round-robin so the
    #: draw sequence, and with it every timing in the day, is what it was before families.
    families: tuple[str, ...] = ("apparel", "home", "electronics")
    #: Which building: the site's id and name, and the profile its layout is
    #: composed from (``generator/profiles/<profile>.json``). The building is part of the
    #: world, so a scenario — which cannot touch the world — can never swap it under a
    #: comparison.
    site: str = "DC-01"
    site_name: str = "Sample Distribution Centre"
    profile: str = "standard"

    def __post_init__(self) -> None:
        for name in ("skus", "orders", "inbound_asns", "seed"):
            if getattr(self, name) < 0:
                raise ConfigError(f"world.{name} cannot be negative")
        if not self.skus and (self.orders or self.inbound_asns):
            raise ConfigError("world.skus must be at least one when orders or receipts are requested")


# --------------------------------------------------------------------------------------
# Policy — how the operation answers it
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RosterConfig:
    """Headcount by role. Sized so the day's work fits the window; the gate for any
    change is the same one that sized it — zero events after the window end."""

    order_pickers: int = 9
    case_pickers: int = 4
    bulk_forklifts: int = 3
    putaway_trucks: int = 2
    #: Two could not keep the forward faces stocked. Pickers arrived at empty faces and
    #: stood there — 19.6 h of it across the day, one stop waiting 48 minutes, and the
    #: replay showed people frozen in aisles. Four brings it to 1.9 h. The old figure is
    #: kept as the `replen-starved` scenario rather than as the default, because a
    #: deliberately-starved building is worth being able to show and is not worth shipping
    #: as the building.
    replen_trucks: int = 4
    packers: int = 4
    receivers: int = 3
    shippers: int = 3
    loaders: int = 5
    #: Collaborative robots, which need a building with a robot pick module. Zero is
    #: the conventional building, unchanged: with any, the each-pick lane's work becomes robot
    #: missions, and the roster usually drops its order pickers to match. A zone picker keeps
    #: to one zone of the module and picks into whichever robot is waiting at a bay there; an
    #: inductor works one of the module's stations, taking a robot's finished cartons off onto
    #: the belt and loading its next ones.
    robots: int = 0
    zone_pickers: int = 0
    inductors: int = 0
    #: The people who build pallets at the ends of a robot zone's sort lanes, each working a
    #: group of neighbouring lanes. A robot run needs at least one.
    palletizers: int = 0
    #: A shuttle module's people: an operator at each goods-to-person station that
    #: is staffed, and the decant operators who fill totes from pallets. Both need a building
    #: with a shuttle module.
    gtp_pickers: int = 0
    decanters: int = 0
    #: The cart building's pickers: each walks a cart of shipping cartons round
    #: the pick module with a handheld. They need a building with a pick module and no robots.
    cart_pickers: int = 0


@dataclass(frozen=True)
class WaveConfig:
    """Wave releases across the window, and the same-day order cutoff."""

    interval_minutes: float = 35.0
    first_offset_minutes: float = 20.0
    last_release_hours: float = 9.6
    order_cutoff_hours: float = 9.5
    #: Hours of replenishment lead ahead of each wave.
    replen_lead_minutes: float = 15.0
    #: How work is released. ``clock`` is the cadence above: an order joins the first wave at
    #: or after its own release time. ``truck`` is release by truck, on a day with store routes
    #: (``world.demand.routes``), and the cadence above is unread: each truck is its own wave,
    #: with a latest release worked back from its departure by ``downstream_minutes`` for sort,
    #: palletize, stage and load, ``buffer_minutes``, and its picking time at the building's
    #: standard rate, ``standard_lines_per_hour`` a picker or a station times the roster's
    #: pickers or staffed stations, or in a robot building a zone associate times the roster's
    #: zone associates. Where departures bunch, the pass leaves room for the trucks
    #: behind, so the crew is never asked for more than it has. Trucks whose departures fall
    #: within ``run_minutes`` of the first, one a route, release together as a run, at the
    #: earliest latest release among them. With ``pull_forward``, when the pickers or stations
    #: run out of released work, the next truck in departure order whose route's sort lane and
    #: staging lanes have room releases early. The 45 and the 30 are design values (the 45
    #: assumed); the rate is each building's, measured.
    #: With ``policy.standards.on`` each truck's downstream time and replenishment lead are its
    #: own engineered standards and ``downstream_minutes`` and ``replen_lead_minutes`` are unread;
    #: in a cart building a truck's own latest release also leaves its longest cart, a full cart
    #: (``cart.positions``) of its mean carton at one picker's standard rate.
    release: str = "clock"
    downstream_minutes: float = 45.0
    buffer_minutes: float = 30.0
    standard_lines_per_hour: float = 0.0
    run_minutes: float = 60.0
    pull_forward: bool = True
    #: Release by truck only: a truck is pulled forward only once each of its lines can be
    #: allocated where it is picked, the SKU's face in a building of slots or the module in a
    #: shuttle building, as far as the day's stock can cover it. The day's stock for a truck is
    #: what opened in the building and what the inbound appointments bring by its own latest
    #: release, met truck by truck in departure order, so the same lines wait in both study
    #: buildings. A truck that waits holds back its route's later trucks and any later truck that
    #: needs the SKU it waits for. A truck whose run comes due while it waits goes once stocked,
    #: and at its own latest release whatever. Off, a truck is pulled forward with whatever its
    #: faces hold. Not part of the study's design, which is silent on stock; it is how a
    #: warehouse system allocates at release, assumed.
    release_when_stocked: bool = False

    def __post_init__(self) -> None:
        if self.release not in ("clock", "truck"):
            raise ConfigError(f"unknown release '{self.release}' (known: clock, truck)")
        if self.release == "truck" and self.standard_lines_per_hour <= 0:
            raise ConfigError("release by truck needs the building's standard rate: set policy.waves.standard_lines_per_hour")
        if self.downstream_minutes < 0 or self.buffer_minutes < 0:
            raise ConfigError("downstream_minutes and buffer_minutes are times before departure, never negative")
        if self.run_minutes <= 0:
            raise ConfigError("run_minutes is a span of departures, and must be positive")


@dataclass(frozen=True)
class DispatchConfig:
    """Outbound trailer policy."""

    units_per_trailer: int = 30
    #: How long freight may stand staged before the staging-dwell finding reports it.
    max_stage_dwell_minutes: float = 60.0
    #: Live loading: a trailer leaves this long before the earliest ship-by
    #: aboard, full or not, and holds its door no longer than the second number.
    depart_before_ship_by_minutes: float = 10.0
    max_on_door_minutes: float = 60.0
    #: Scheduled trucks, on a day with store routes (``world.demand.routes``); unread on any
    #: other day. A trailer arrives at the gate ``yard_lead_minutes`` before it is called to its
    #: route's door, is on the door ``spot_before_minutes`` before its departure and loads its
    #: pallets as they are staged. Complete, it leaves at its departure. Missing freight, it
    #: waits up to ``hold_for_freight_minutes`` and then leaves; what is not aboard has missed
    #: its truck and goes on the route's next truck. Its freight should be staged
    #: ``staged_by_minutes`` before departure, the milestone the study reports. The 60 and 15
    #: are design values, the gate lead and the 30 are assumed. With
    #: ``policy.standards.on`` a truck's staged-by time is its own standard, its pallets loaded
    #: and the door shut, and ``staged_by_minutes`` is unread.
    spot_before_minutes: float = 60.0
    yard_lead_minutes: float = 20.0
    hold_for_freight_minutes: float = 15.0
    staged_by_minutes: float = 30.0
    #: A scheduled trailer is shut and sealed this long before it pulls off: the live
    #: dispatcher's 90 s. And a loader does not start a pallet that missed an earlier truck
    #: within ``carried_cutoff_seconds`` of the doors shutting, so the truck it rides is not
    #: held by it: the longest loading cycle measured on the study's days is 53 s (order books
    #: 42 to 45, both buildings, fetch, haul and stow).
    door_close_seconds: float = 90.0
    carried_cutoff_seconds: float = 60.0


@dataclass(frozen=True)
class ServiceTimesConfig:
    """Handling-time ranges, milliseconds. Drawn uniformly."""

    pick_ms: tuple[int, int] = (20_000, 45_000)
    pack_ms: tuple[int, int] = (40_000, 90_000)
    putaway_ms: tuple[int, int] = (30_000, 60_000)
    replen_ms: tuple[int, int] = (45_000, 90_000)
    receive_ms: tuple[int, int] = (20_000, 40_000)
    load_ms: tuple[int, int] = (8_000, 16_000)
    load_pickup_ms: int = 6_000
    wrap_ms: int = 60_000
    carton_to_pallet_ms: int = 9_000
    build_timeout_ms: int = 12 * 60_000
    #: Collaborative picking, all assumed until a site's data fits them. A pick into
    #: a robot is shorter than a pick onto a cart: no cart to manage, and the robot's screen
    #: says what and where. Induct is putting an empty container on a robot and scanning it;
    #: unload is taking a full one off at a pack station. Both per container.
    amr_pick_ms: tuple[int, int] = (12_000, 25_000)
    induct_ms: tuple[int, int] = (10_000, 20_000)
    unload_ms: tuple[int, int] = (6_000, 12_000)
    #: A goods-to-person station, all assumed until a site's data fits them. A pick
    #: is reach, take, put to the lit carton and confirm, plus a little for each further unit;
    #: the system indexes the next source tote into the port; a carton is opened by scanning an
    #: erected one into a position, and closed and set on the belt.
    gtp_pick_ms: tuple[int, int] = (4_000, 7_000)
    gtp_unit_ms: int = 1_000
    gtp_tote_ms: int = 2_500
    gtp_open_ms: tuple[int, int] = (4_000, 7_000)
    gtp_close_ms: tuple[int, int] = (5_000, 8_000)
    #: Decant: scanning a pallet in and stripping its wrap, then each case opened
    #: and its units placed into the tote.
    decant_pallet_ms: tuple[int, int] = (60_000, 90_000)
    decant_case_ms: tuple[int, int] = (22_000, 36_000)
    #: Cart picking with a handheld (the cart building): park the cart, find the
    #: slot, scan it, take the units, scan one, put to the carton, confirm; a little for each
    #: further unit. Setting a labelled carton on the cart, and closing one onto the belt.
    cart_pick_ms: tuple[int, int] = (14_000, 30_000)
    cart_unit_ms: int = 1_000
    cart_setup_ms: tuple[int, int] = (15_000, 25_000)
    cart_drop_ms: tuple[int, int] = (6_000, 10_000)
    #: The receiver's time a pallet off the trailer (into the trailer, lift, out, set down,
    #: check and scan), and a lot of cases broken out onto a mixed pallet: its fixed part
    #: drawn, plus ``receipt_case_ms`` for each of its cases. The defaults are the twin's first
    #: draw, which took a lot as long as a pallet whatever its cases.
    receipt_pallet_ms: tuple[int, int] = (18_000, 45_000)
    receipt_lot_ms: tuple[int, int] = (18_000, 45_000)
    receipt_case_ms: int = 0
    #: A reach truck's handling at a rack position whose mast runs (square up, reach in, set
    #: down or take, reach back out, scan), besides the mast's run up and back down.
    rack_handling_ms: int = 6_000
    #: Cases into a pick slot, from a mixed pallet on a putaway tour or a replenishment's
    #: pallet at its face: a stop for the slot (stop, square up, scan it) and each case. With
    #: ``slot_stop_ms`` 0 the stop and the cases are half the putaway or replenishment draw,
    #: as before, whatever the cases.
    slot_stop_ms: int = 0
    slot_case_ms: int = 0


#: The shipping carton, outside: length, width and height in metres. One size, as every
#: CARTONIZE event records it (``cartonDims``).
SHIPPING_CARTON_M = (0.4, 0.3, 0.25)


@dataclass(frozen=True)
class PalletConfig:
    """What one outbound pallet may hold (``pallet.py``).

    A pallet of shipping cartons closes on cube or on weight, whichever comes first: a carton
    that does not fit starts the next pallet. Its cube is the footprint times the build height
    times ``fill``, the share of that block a hand-built pallet of cartons fills. A case picked
    to a pallet takes the share of a pallet its item's cases-per-pallet gives it, and a full
    pallet is its item's cases-per-pallet. All five are assumed: a 48 by 40 inch pallet built
    60 inches high above the deck, 85 percent full, 1,500 pounds. Set them to the site's own.
    """

    length_m: float = 1.219
    width_m: float = 1.016
    build_height_m: float = 1.524
    fill: float = 0.85
    max_kg: float = 680.0

    def __post_init__(self) -> None:
        limits = (self.length_m, self.width_m, self.build_height_m, self.max_kg)
        # Stated as what must hold, so a value that is not a number at all is refused too.
        if not all(math.isfinite(v) and v > 0 for v in limits):
            raise ConfigError("policy.pallet: the footprint, the build height and the weight limit are numbers above zero")
        if not 0 < self.fill <= 1:
            raise ConfigError("policy.pallet.fill is the share of the pallet's block that freight fills, above 0 and at most 1")
        # A pallet that cannot take one shipping carton has no stack to record.
        length, width, height = SHIPPING_CARTON_M
        fits = max(self.length_m, self.width_m) >= length and min(self.length_m, self.width_m) >= width
        if not fits or self.build_height_m < height or self.litres < length * width * height * 1000.0:
            raise ConfigError(
                f"policy.pallet: the footprint, the build height and the cube take at least one shipping carton, "
                f"{length} by {width} m and {height} m high"
            )

    @property
    def litres(self) -> float:
        """The cube one pallet takes."""
        return self.length_m * self.width_m * self.build_height_m * self.fill * 1000.0


@dataclass(frozen=True)
class PickingConfig:
    """Pick methodology — how order lines become tours.

    ``discrete`` is one tour per order, which is what a small DC runs and what this model
    began as. ``batch`` sends one picker for several orders at once and sorts them at
    pack; ``cluster`` is the same trip with the orders kept separate on the cart, so no
    downstream sortation is needed. The trade is the demo's point: batching collapses
    travel and inflates the pack-out step.
    """

    method: str = "discrete"
    #: Orders per tour for batch and cluster picking. Ignored by ``discrete``.
    batch_size: int = 4
    #: A cart's physical limit — the cluster method cannot exceed it.
    max_cart_positions: int = 6
    #: Extra handling per additional order on a batched tour, at the face and at pack.
    batch_sort_ms: int = 7_000
    #: Skip a face that has no stock yet and come back to it, rather than standing in
    #: front of the previous face until the replenishment lands.
    #:
    #: Off, a tour walks its sequence in order and absorbs the wait wherever it falls,
    #: which is what this model did: one picker stood motionless for 15 minutes because a
    #: face three aisles away would not be restocked until 13:02, and the worst single
    #: stop waited 48. On, the tour takes the stops it can serve and returns to the
    #: starved ones in the order they become available — which is what a picker with a
    #: handheld actually does. It trades travel for waiting; the point of the flag is that
    #: the trade is measurable rather than asserted.
    defer_starved_stops: bool = True


@dataclass(frozen=True)
class PhysicsConfig:
    """Everything the renderer must agree with the generator about, carried in the
    bundle as ``meta.params`` rather than mirrored as constants."""

    walk_speed: float = 1.3
    forklift_speed: float = 2.5
    order_picker_speed: float = 2.2
    truck_speed: float = 4.0
    yard_manoeuvre_speed: float = 1.8
    yard_road_speed: float = 2.8
    conveyor_speed: float = 1.6
    #: A collaborative robot's travel speed, assumed. Public figures run from about 1.2 to
    #: 1.8 m/s; robots slow in aisles shared with people, and this is that working speed.
    amr_speed: float = 1.2
    #: A person walking a loaded pick cart, assumed: a little under walking pace.
    cart_speed: float = 1.1
    #: Mast: metres per rack level and hoist speed.
    level_height_m: float = 2.4
    hoist_speed_mps: float = 0.6
    #: Keep-right lane offset in shared corridors.
    lane_offset_m: float = 0.85


@dataclass(frozen=True)
class AmrConfig:
    """How the robot fleet is fitted out. Headcount is in the roster."""

    #: The carton carrier: ``tray`` carries one carton, so one order per mission; ``array``
    #: carries up to four, one order each.
    top: str = "tray"
    #: Each zone picker keeps to one zone of the module and the robots come to them, as
    #: associates work on a collaborative-robot floor. Off, the nearest free zone picker comes
    #: from anywhere in the module, which at 4 people to 12 robots was 70% walking.
    zones: bool = True
    #: Each zone associate keeps a cell of their zone, on a day of shifts: the zone's bays in
    #: equal runs of neighbouring bays, one run to each of the zone's associates on shift
    #: (`shifts.cell_of`). A cell's robots are its own associate's while they are at work, the
    #: nearest first, and the associate of a cell next to it steps in only with no robot waiting
    #: in their own (`Shifts.helps_post`), or when they already stand free at the bay the robot
    #: comes to. A robot goes first to the bay of its own whose cell has the fewest robots
    #: waiting, and its associate is called when it stands at the bay (`flows/amr.py`). Off, a
    #: zone's associates share all of it and whoever can be there soonest is called as the robot
    #: sets off, which on the store day had 20 associates walk 13 seconds to a stop and stand 3
    #: more waiting for the robot, to 24 picking.
    cells: bool = False

    def __post_init__(self) -> None:
        if self.top not in ("tray", "array"):
            raise ConfigError(f"unknown robot top '{self.top}' (known: array, tray)")
        if self.cells and not self.zones:
            raise ConfigError("a cell is a part of an associate's zone: set policy.amr.zones")

    @property
    def containers(self) -> int:
        return 1 if self.top == "tray" else 4


@dataclass(frozen=True)
class AsrsConfig:
    """How a shuttle module is run. Headcount is in the roster.

    Machine rates are assumed from public specification sheets for tote shuttle systems, and
    are policy so a site replaces them with its own system's.
    """

    #: Where a tote is stored. ``velocity`` puts the fastest SKUs' totes nearest the lifts;
    #: ``closest`` takes the free position nearest the lift whatever the SKU; ``random`` takes
    #: any free position.
    slotting: str = "velocity"
    #: Spread a SKU's totes over the aisles, so no aisle carries a SKU alone.
    aisle_spread: bool = True
    #: Keep the two depths of a position pair to one SKU, so the rear tote is never blocked
    #: by a different one.
    depth_pairing: bool = True
    #: Let slow, small SKUs share a tote in halves and quarters.
    compartments: bool = True
    #: Cartons a station works at once.
    carton_positions: int = 4
    #: Source totes a station may have called at once, standing on its in-feed and on their
    #: way to it. A station further round the loop is allowed one more for every
    #: ``station_ride_ms`` longer its totes ride than the nearest station's, so every in-feed
    #: stays as full: a controller's release window, tuned as a site would tune it.
    station_queue: int = 6
    station_ride_ms: int = 7_000
    #: A station prefers the carton that shares SKUs with totes already coming to it.
    affinity: bool = True
    #: Decant ahead (the study's new day): a decant station with nothing to do takes the reserve
    #: pallet of the SKU with the fewest days of cover in the module, while that is under this
    #: many days of its forecast, and decants it. Zero is off: decant only on demand.
    decant_ahead_days: float = 0.0
    #: Decant ahead goes on once picking is over, while a decant station is worked (a night
    #: shift), until no SKU is under the ahead cover or no empty tote can come. Off, decant
    #: ahead stops with the last pick, as before.
    decant_ahead_after_picking: bool = False
    #: A mixed pallet of case lots from receiving is decanted lot by lot with the lots a truck
    #: is waiting for first (decant on demand), the truck leaving first first, and the rest in
    #: the order they were stacked. Off, every lot goes in the order it was stacked, as before.
    #: Assumed: a decanter takes the lot the dock is short of off the pallet first.
    decant_wanted_lots_first: bool = False
    #: Decant on demand for the trucks next in line (release by truck): when a truck's
    #: replenishment is planned, each SKU it takes more of than the module holds goes to the
    #: front of decant, its case lots at receiving or a pallet called from reserve, the truck
    #: leaving first going first. Off, decant takes its work by days of cover only. The cart
    #: building's demand layer does the same for its faces (`flows/restock.py`). Assumed.
    demand_decant: bool = False
    #: A SKU is replenished when its stock in the system, less what released work will take,
    #: falls below this many days of its forecast, and a whole pallet is decanted. On a day
    #: that runs out of empty totes after its last pick, a pallet's remainder goes back to
    #: reserve. The plan runs out on no order book of 42 to 52. The two-day trigger runs out
    #: on every one, and sends 12 to 1,076 units a day back to reserve.
    trigger_days: float = 1.0
    #: What a shipping carton holds: usable litres, kilograms, and lines at most.
    carton_litres: float = 26.0
    carton_kg: float = 14.0
    carton_lines: int = 16
    #: A tote's usable litres and its payload in kilograms.
    tote_litres: float = 44.0
    tote_kg: float = 30.0
    #: Empty totes in storage as the day opens. Decant draws on them for what the totes the
    #: stations pick empty do not cover: on order books 42 to 51 it fetches 358 to 616 a day
    #: and takes 89 to 144 straight from the stations, and the 600 last every day. Assumed.
    opening_empty_totes: int = 600
    #: The share of each level's front positions, aisle by aisle, that storing a tote leaves
    #: free so a shuttle can always set a blocking tote aside on its own level. A store that
    #: would take a level into it goes to another level or aisle. Shuttle and multi-deep
    #: systems are run with 10 to 15% of positions free for relocations (practitioners' rule
    #: of thumb); 10% here, 16 of a level's 160. Without it the no-pairing arm, its rack 83%
    #: full at the open, left a level with no free position on 6 order books of 11 and could
    #: not set a tote aside. A level's last free position is never stored into, whatever this
    #: is. Assumed.
    aside_reserve: float = 0.10
    shuttle_speed: float = 4.0
    shuttle_accel: float = 2.0
    shuttle_transfer_ms: int = 3_000
    shuttle_deep_ms: int = 1_500
    lift_speed: float = 5.0
    lift_accel: float = 5.0
    lift_transfer_ms: int = 2_000
    conveyor_speed: float = 1.2

    def __post_init__(self) -> None:
        if self.slotting not in ("velocity", "closest", "random"):
            raise ConfigError(f"unknown asrs slotting '{self.slotting}' (known: closest, random, velocity)")
        if not 1 <= self.carton_positions <= 4:
            raise ConfigError("a station works 1 to 4 cartons at once")
        if self.station_queue < 1:
            raise ConfigError("a station needs room for at least one source tote")
        if self.station_ride_ms <= 0:
            raise ConfigError("station_ride_ms is a ride time, and must be positive")
        if not 0.0 <= self.aside_reserve < 1.0:
            raise ConfigError("aside_reserve is a share of a level's front positions, from 0 up to but not 1")


@dataclass(frozen=True)
class CartConfig:
    """How cart picking is run in the cart building."""

    #: Shipping cartons a cart carries: one order's carton in each position. The carton
    #: itself is the one a goods-to-person station fills (``asrs.carton_*``), so both
    #: buildings cartonize an order the same way.
    positions: int = 8
    #: Cartons on a cart whose most urgent carton is Express: a short tour, so hot orders are
    #: not held for a full cart's walk. Assumed; a site tunes its own priority release.
    express_positions: int = 4
    #: Carts that may work one bay at once. One is the robot rule the cart flow was built on:
    #: one unit to a bay's stopping point. A bay is 3.33 m of shelving and a cart with its
    #: picker 1.2 m long, so two fit end to end along it: at two, each bay has a second stand
    #: 1.5 m behind its own point on the pick loop (`facility.CART_STAND_BEHIND`,
    #: `flows/cartpick.py`). Three do not fit. The cart building's study arm runs two.
    carts_per_bay: int = 1

    def __post_init__(self) -> None:
        if not 1 <= self.positions <= 8:
            raise ConfigError("a pick cart carries 1 to 8 cartons")
        if not 1 <= self.express_positions <= self.positions:
            raise ConfigError("an Express cart carries 1 carton to as many as a full cart")
        if self.carts_per_bay not in (1, 2):
            raise ConfigError("a bay takes one cart or two: a third does not fit along 3.33 m of shelving")


@dataclass(frozen=True)
class RestockConfig:
    """How pick faces are replenished from reserve (the study's new day).

    ``layered`` off is replenishment as it was: a face is topped up only when a wave's lines
    are planned against it. On, replenishment runs all day in the layers a warehouse system
    runs, each raised as a task the reach trucks take most urgent first: *hot*, released work
    at a face already more than it holds; *demand*, a truck about to be released whose lines
    at a face are more than it holds; *min*, a face at or under its minimum with room for
    more; and *top-off*, a face under its maximum by at least ``topoff_min_cases`` cases while
    a reach truck stands idle, the face with the fewest days of cover first. Each fills the
    face to its maximum.
    A top-off is offered to idle trucks every ``topoff_poll_seconds`` and whenever one frees,
    until picking is over. The layers and their order are design choices; the case and the poll
    are assumed.
    """

    layered: bool = False
    topoff_min_cases: int = 1
    topoff_poll_seconds: float = 120.0

    def __post_init__(self) -> None:
        if self.topoff_min_cases < 1:
            raise ConfigError("a top-off brings at least one case")
        if self.topoff_poll_seconds <= 0:
            raise ConfigError("topoff_poll_seconds is above zero")


#: Roster fields a night shift may carry: decant and replenishment only (a design choice).
NIGHT_ROLES = ("decanters", "replen_trucks")


@dataclass(frozen=True)
class ShiftConfig:
    """Who works when (the shuttle study's new day).

    Off, everyone on the roster is on from the window's open until the day's work is done, as
    before. On, each person works one shift: ``late_crew`` and ``night_crew`` name the heads of
    each roster field on the late and the night shift, and the rest of the roster works the
    early shift. Hours are from the window's open (06:00), so early is 06:00 to 14:30, late
    09:30 to 18:00 and night 18:00 to 02:30. Each person has an unpaid lunch and two paid
    breaks, each falling so long after their shift starts, the first of a role's people on a
    shift at the time given and the rest staggered after them, ``stagger_minutes`` apart in
    turn over ``stagger_groups``, so a role's crew in any hour is fractional. A break is taken
    at the first moment its person is free at or after its time, for its full length. A person
    takes no new work after their shift ends and finishes what is in hand; the last shift of
    a role keeps taking work that is waiting, as overtime. Decant is the exception: past its
    people's shift end it finishes the totes already called and starts no new pallet, and
    what it leaves is what a night shift is for. A station operator with a break due closes
    the station's open cartons and opens no new one first; past the shift end the last
    shift's station operators work on while released work waits.

    ``moves``: idle people take other work (the study's design): a cart picker palletizes
    and loads, a station operator decants, a replenishment driver puts away and receives.

    The shift times, the lunch and the breaks are design values (lunch and breaks assumed); the
    gap times and the stagger are assumed.
    """

    on: bool = False
    early_hours: tuple[float, float] = (0.0, 8.5)
    late_hours: tuple[float, float] = (3.5, 12.0)
    night_hours: tuple[float, float] = (12.0, 20.5)
    lunch_minutes: float = 30.0
    break_minutes: float = 15.0
    first_break_hours: float = 2.0
    lunch_hours: float = 4.0
    second_break_hours: float = 6.25
    stagger_minutes: float = 15.0
    stagger_groups: int = 4
    late_crew: dict = field(default_factory=dict)
    night_crew: dict = field(default_factory=dict)
    moves: bool = False

    def __post_init__(self) -> None:
        for name, (start, end) in (("early", self.early_hours), ("late", self.late_hours), ("night", self.night_hours)):
            if not 0 <= start < end:
                raise ConfigError(f"the {name} shift starts at or after the window opens and ends after it starts")
        if self.lunch_minutes < 0 or self.break_minutes < 0 or self.stagger_minutes < 0 or self.stagger_groups < 1:
            raise ConfigError("lunch, breaks and the stagger are never negative, and a stagger has at least one group")
        if not 0 <= self.first_break_hours <= self.lunch_hours <= self.second_break_hours:
            raise ConfigError("the first break, the lunch and the second break fall in that order")
        known = {f.name for f in fields(RosterConfig)}
        for name, crew in (("late_crew", self.late_crew), ("night_crew", self.night_crew)):
            for key, heads in crew.items():
                if key not in known:
                    raise ConfigError(f"shifts.{name} names '{key}', which is not a roster field")
                if not isinstance(heads, int) or heads < 0:
                    raise ConfigError(f"shifts.{name}.{key} is a number of people, never negative")
        if set(self.night_crew) - set(NIGHT_ROLES):
            raise ConfigError(f"a night shift is for decant and replenishment only ({', '.join(NIGHT_ROLES)})")
        if (self.late_crew or self.night_crew or self.moves) and not self.on:
            raise ConfigError("shift crews and moves need shifts on: set policy.shifts.on")


@dataclass(frozen=True)
class StandardsConfig:
    """Engineered labour standards for the dock-to-stock chain and the outbound chain the
    release plan uses. Values here without a stated source are assumed. A task's standard is its
    elements' normal times by how often each occurs, plus travel at the twin's speeds over the
    building's own distances, plus a personal, fatigue and delay allowance (PF&D).

    Off, every planning window on the chain is the assumed figure its own field gives
    (``policy.waves.downstream_minutes``, ``replen_lead_minutes``,
    ``policy.dispatch.staged_by_minutes``) and receipts count for release planning from their
    appointment. On, each is computed from the standards, allowance included (`standards.py`):
    a truck's downstream time and staged-by time by its pallets, a truck's replenishment lead
    by the replenishment its lines are planned to need, and a receipt's dock-to-stock time by
    its pallets, lots and cases.

    Normal times are seconds. Each one's source, or that it is assumed, is in the labour
    standards file the study's configs name (``generator/labor-standards/store-day.json``). On
    a run that names a file the simulation's handling times are set to the normal times,
    without the allowance (`standards_file.py`): the simulation spends the time an allowance
    stands for as travel, queues and breaks of its own, and adding it to handling would count
    it twice.
    """

    on: bool = False
    #: Allowances (PF&D), a share of normal time: equipment tasks personal 5, basic fatigue 4
    #: and delay 3; manual handling the same with 2 more for standing and lifting.
    equipment_allowance: float = 0.12
    manual_allowance: float = 0.14
    #: Truck elements.
    fork_floor_pickup_s: float = 10.0
    fork_floor_setdown_s: float = 8.0
    fork_rack_handling_s: float = 18.0
    scan_s: float = 4.0
    #: Receiving.
    pallet_check_s: float = 30.0
    lot_check_s: float = 15.0
    case_floor_to_pallet_s: float = 10.5
    #: A mean pallet position's distance inside a trailer from its door, metres, and the speed
    #: a truck moves at inside it.
    trailer_depth_m: float = 8.0
    trailer_speed_mps: float = 1.5
    #: Cases to a pick slot.
    slot_stop_s: float = 4.0
    case_to_slot_s: float = 6.0
    #: Outbound.
    carton_to_pallet_s: float = 7.1
    pallet_label_s: float = 10.0
    pallet_wrap_s: float = 60.0
    #: Decant, per case, allowance and set-up included: a design value of 80 cases a decanter-hour.
    decant_case_standard_s: float = 45.0
    #: The study's handling-time draws spread this share either side of a normal time.
    spread: float = 0.2

    def __post_init__(self) -> None:
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name != "on" and (not isinstance(v, (int, float)) or v < 0):
                raise ConfigError(f"policy.standards.{f.name} is a time, a distance, a speed or a share, never negative")
        if self.trailer_speed_mps <= 0:
            raise ConfigError("policy.standards.trailer_speed_mps must be positive")
        if self.spread >= 1:
            raise ConfigError("policy.standards.spread is a share of a normal time, below 1")


@dataclass(frozen=True)
class PolicyConfig:
    """Every decision the operation gets to make. This is what a scenario varies."""

    roster: RosterConfig = field(default_factory=RosterConfig)
    waves: WaveConfig = field(default_factory=WaveConfig)
    dispatch: DispatchConfig = field(default_factory=DispatchConfig)
    times: ServiceTimesConfig = field(default_factory=ServiceTimesConfig)
    pallet: PalletConfig = field(default_factory=PalletConfig)
    picking: PickingConfig = field(default_factory=PickingConfig)
    physics: PhysicsConfig = field(default_factory=PhysicsConfig)
    amr: AmrConfig = field(default_factory=AmrConfig)
    asrs: AsrsConfig = field(default_factory=AsrsConfig)
    cart: CartConfig = field(default_factory=CartConfig)
    restock: RestockConfig = field(default_factory=RestockConfig)
    shifts: ShiftConfig = field(default_factory=ShiftConfig)
    standards: StandardsConfig = field(default_factory=StandardsConfig)
    #: Named strategies, resolved through their registries at use time so an unknown name
    #: fails with the list of known ones rather than silently falling back.
    slotting: str = "velocity"
    routing: str = "serpentine"
    #: How much a replenishment brings once a face is triggered (its stock below the wave's
    #: demand or its minimum). ``wave`` brings what covers the wave and rebuilds the minimum;
    #: ``capacity`` fills the face, the min/max rule. A robot module's shelf slots hold a few
    #: cases, and topping them up by the wave sent a truck into the robot aisles every half
    #: minute with a median eight units.
    replenish_to: str = "wave"
    #: Where a received pallet is put away. ``slot`` is the rule the standard building and the
    #: robot study run: the first empty position of the reserve its SKU's slot names, else the
    #: last of them whatever it holds, else the SKU's bulk block, and a pallet with none of
    #: those stays on the receiving spot. ``free`` sends every pallet to a position that is
    #: empty: one of its slot's own, else the free rack reserve position nearest the slot,
    #: which from then on feeds the slot; a pallet with nowhere to go is refused at receipt and
    #: its trailer's UNLOAD_END says why. Both buildings of the shuttle study run ``free``. The
    #: cart-pick building's slower SKUs have no reserve at all, and under ``slot`` 741 of its 927
    #: received pallets on order books 42 to 51 stood on the receiving spots all day. In the
    #: shuttle building a fast SKU has one reserve position, and under ``slot`` 90 of 91 received
    #: pallets on order book 42 were stacked onto the pallet in it, with 720 of the building's
    #: 1,680 reserve positions empty.
    putaway_to: str = "slot"

    def __post_init__(self) -> None:
        if self.replenish_to not in ("wave", "capacity"):
            raise ConfigError(f"unknown replenish_to '{self.replenish_to}' (known: capacity, wave)")
        if self.putaway_to not in ("slot", "free"):
            raise ConfigError(f"unknown putaway_to '{self.putaway_to}' (known: free, slot)")
        if self.amr.cells and not self.shifts.on:
            raise ConfigError("cells are shared out among the associates on shift: set policy.shifts.on")


# --------------------------------------------------------------------------------------
# Disruptions — the second kind of variant
# --------------------------------------------------------------------------------------


#: What can go wrong, and what ``target`` means for each.
DISRUPTION_KINDS = {
    "door_out": "a dock door is unavailable; target is a door id, or '*' for any one door",
    "worker_absent": "a person does not come in; target is a resource id or a role name",
    "equipment_down": "a powered unit is out of service; target is a resource id",
    "trailer_late": "outbound appointments slip; target is a carrier id or '*'",
}


@dataclass(frozen=True)
class Disruption:
    """Something going wrong, bounded in time.

    A disruption is a diff against the same world as a policy change, which is why they
    live in the same scenario and run through the same comparison. The difference is only
    that one is a decision and the other is not.
    """

    kind: str
    target: str = "*"
    start_minutes: float = 0.0
    duration_minutes: float = 60.0
    #: For ``trailer_late``, how far the appointment slips.
    delay_minutes: float = 90.0

    def __post_init__(self) -> None:
        if self.kind not in DISRUPTION_KINDS:
            known = ", ".join(sorted(DISRUPTION_KINDS))
            raise ConfigError(f"unknown disruption kind '{self.kind}' (known: {known})")
        for field_name in ("start_minutes", "duration_minutes", "delay_minutes"):
            value = getattr(self, field_name)
            if not math.isfinite(value) or not math.isfinite(value * 60_000):
                raise ConfigError(f"disruption {field_name} must be finite")
        if self.duration_minutes < 0:
            raise ConfigError("disruption duration cannot be negative")
        if self.kind == "trailer_late" and self.delay_minutes < 0:
            raise ConfigError("trailer delay cannot be negative")

    @property
    def window_ms(self) -> tuple[int, int]:
        start = int(self.start_minutes * 60_000)
        return start, start + int(self.duration_minutes * 60_000)

    def covers(self, at_ms_into_window: int) -> bool:
        start, end = self.window_ms
        return start <= at_ms_into_window < end


# --------------------------------------------------------------------------------------
# The whole configuration
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StandardsFileRef:
    """The labour standards file a configuration is built on (`standards_file.py`): what a run
    records of it, and which handling times were given a value and not left to the elements."""

    #: The file's own name and the digest of its values. Never where it was read from.
    name: str
    digest: str
    #: ``policy.times`` fields given a value: by the file's ``times``, the config, the scenario
    #: or ``--fitted``. Every other field ``standards.handling_times`` produces is computed from
    #: the elements once the building is built (`standards_file.derive_times`).
    explicit_times: frozenset[str] = frozenset()
    #: The fields that were computed, in the order they are produced. Empty until then.
    derived: tuple[str, ...] = ()

    def to_json(self) -> dict:
        """The block a run writes as ``meta.standardsFile``."""
        return {"name": self.name, "digest": self.digest, "derived": list(self.derived)}


@dataclass(frozen=True)
class SimulationConfig:
    world: WorldConfig = field(default_factory=WorldConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    disruptions: tuple[Disruption, ...] = ()
    #: What to call this run in a comparison. Free text; not part of the world.
    name: str = "baseline"
    #: The labour standards file ``policy.standards`` and ``policy.times`` start from, when the
    #: config or ``--standards`` names one. None is a run on the defaults above, as before.
    standards_file: StandardsFileRef | None = None

    def __post_init__(self) -> None:
        if self.policy.waves.release == "truck" and self.world.demand.routes == 0:
            raise ConfigError("release by truck needs a day of store routes: set world.demand.routes")

    def params_json(self) -> dict:
        """The physics block as it is written into ``meta.params``."""
        physics = self.policy.physics
        return {
            "speeds": {
                "walk": physics.walk_speed,
                "forklift": physics.forklift_speed,
                "orderPicker": physics.order_picker_speed,
                "truck": physics.truck_speed,
                "yardManoeuvre": physics.yard_manoeuvre_speed,
                "yardRoad": physics.yard_road_speed,
                "conveyor": physics.conveyor_speed,
                "amr": physics.amr_speed,
                "cart": physics.cart_speed,
            },
            "mast": {
                "levelHeightM": physics.level_height_m,
                "hoistSpeedMps": physics.hoist_speed_mps,
            },
        }

    def scenario_json(self) -> dict:
        """What this run *is*, for the bundle and for a comparison's header.

        ``world`` is included whole so two bundles can be checked for comparability by
        equality rather than by trusting whoever generated them.
        """
        return {
            "name": self.name,
            "world": asdict(self.world),
            "policy": asdict(self.policy),
            "disruptions": [asdict(d) for d in self.disruptions],
        }

    def disruptions_of(self, kind: str) -> tuple[Disruption, ...]:
        return tuple(d for d in self.disruptions if d.kind == kind)


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------


#: The configuration in force for this run. Modules read through ``active()`` at use
#: time, never at import time, so the CLI can install an overlay before any simulation
#: code runs.
_ACTIVE = SimulationConfig()


def active() -> SimulationConfig:
    return _ACTIVE


def set_active(cfg: SimulationConfig) -> None:
    global _ACTIVE
    _ACTIVE = cfg


class ConfigError(ValueError):
    """A config document that cannot be honoured. Loud, never silently partial."""


#: Settings that are gone, and what a file that still names one is told.
_REPLACED = {
    "policy.times.cartons_per_pallet": (
        "a pallet of cartons closes on cube or weight, set under policy.pallet"
    ),
}


def _overlay(instance: Any, data: dict, path: str) -> Any:
    """Apply a nested dict onto a frozen dataclass tree, rejecting unknown keys."""
    known = {f.name: f for f in fields(instance)}
    updates: dict[str, Any] = {}
    for key, value in data.items():
        if key not in known:
            if f"{path}{key}" in _REPLACED:
                raise ConfigError(f"{path}{key} is no longer a setting: {_REPLACED[f'{path}{key}']}")
            raise ConfigError(f"unknown config key: {path}{key}")
        current = getattr(instance, key)
        if is_dataclass(current) and isinstance(value, dict):
            updates[key] = _overlay(current, value, f"{path}{key}.")
        elif isinstance(current, tuple) and current and not is_dataclass(current[0]):
            if not isinstance(value, (list, tuple)) or len(value) != len(current):
                raise ConfigError(f"{path}{key} expects {len(current)} values")
            updates[key] = tuple(type(c)(v) for c, v in zip(current, value))
        elif isinstance(current, bool):
            if not isinstance(value, bool):
                raise ConfigError(f"{path}{key} must be a boolean")
            updates[key] = value
        elif is_dataclass(current):
            # A block is set field by field: a bare value would land in its first field.
            raise ConfigError(f"{path}{key} is a block of settings and takes an object")
        else:
            updates[key] = type(current)(value)
    return replace(instance, **updates)


def _disruptions(items: Any, path: str) -> tuple[Disruption, ...]:
    if not isinstance(items, list):
        raise ConfigError(f"{path} must be a list of disruptions")
    out = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ConfigError(f"{path}[{i}] must be an object")
        if "kind" not in item:
            raise ConfigError(f"{path}[{i}] must name a disruption kind")
        out.append(_overlay(Disruption(kind="door_out"), item, f"{path}[{i}]."))
    return tuple(out)


def overlay_times(times: ServiceTimesConfig, values: dict) -> ServiceTimesConfig:
    """Fitted ranges onto the service-time config, by the same rules a config file follows."""
    return _overlay(times, values, "policy.times.")


def with_explicit_times(cfg: SimulationConfig, names) -> SimulationConfig:
    """``cfg`` with these ``policy.times`` fields recorded as given a value, so a run on a
    labour standards file does not compute them from the elements. Nothing to record on a run
    that names no file."""
    ref = cfg.standards_file
    if ref is None:
        return cfg
    return replace(cfg, standards_file=replace(ref, explicit_times=ref.explicit_times | frozenset(names)))


def _times_set(policy: Any) -> tuple[str, ...]:
    """The ``policy.times`` fields a policy document sets."""
    times = policy.get("times") if isinstance(policy, dict) else None
    return tuple(times) if isinstance(times, dict) else ()


def load_config(path: str | Path | None, *, standards: str | None = None) -> SimulationConfig:
    """The default configuration, optionally overlaid from a JSON document.

    Overlays the whole tree, world included — this is the "generate me a different day"
    door. Comparisons use ``load_scenario``, which cannot reach the world at all.

    A document may name a labour standards file with a top-level ``standards_file``: a bare
    name is one of ``generator/labor-standards``, anything else a path from the document's own
    directory. ``standards`` names one instead, a path from the working directory (the
    ``--standards`` flag). The file's values go over the defaults and under everything the
    document sets (`standards_file.py`).
    """
    base = SimulationConfig()
    if path is None and standards is None:
        return base
    document: dict = {}
    if path is not None:
        document = json.loads(Path(path).read_text())
        if not isinstance(document, dict):
            raise ConfigError("config document must be a JSON object")
    named = document.pop("standards_file", None)
    if named is not None and not isinstance(named, str):
        raise ConfigError("standards_file names a labour standards file: a name or a path")
    if standards is not None or named is not None:
        # Imported here: the module reads this one's dataclasses.
        import standards_file as standards_file_mod

        where = (
            standards_file_mod.resolve(standards, Path.cwd()) if standards is not None
            else standards_file_mod.resolve(named, Path(path).parent)
        )
        base = standards_file_mod.apply(base, standards_file_mod.load(where))
    disruptions = document.pop("disruptions", None)
    cfg = _overlay(base, document, "")
    if disruptions is not None:
        cfg = replace(cfg, disruptions=_disruptions(disruptions, "disruptions"))
    return with_explicit_times(cfg, _times_set(document.get("policy")))


def load_scenario(path: str | Path, world: WorldConfig | None = None, *, baseline: SimulationConfig | None = None) -> SimulationConfig:
    """A named policy overlay plus disruptions, against a baseline it cannot rewrite.

    The refusal is the point. A twin's whole claim is that the two sides of a comparison
    faced the same day, and a scenario file that could quietly move the order count or the
    seed would turn every measured difference into a coincidence. So the world is supplied
    by the caller — from the baseline — and a scenario naming it fails loudly. The
    baseline policy matters too: a site-specific roster cannot silently reset to
    default when a disruption or one policy field is overlaid.
    """
    document = json.loads(Path(path).read_text())
    if not isinstance(document, dict):
        raise ConfigError("scenario document must be a JSON object")
    if "world" in document:
        raise ConfigError(
            "a scenario cannot set the world: both sides of a comparison must face the "
            "same day. Use --config to generate a different day."
        )
    if "standards_file" in document:
        raise ConfigError(
            "a scenario cannot name a labour standards file: both sides of a comparison start "
            "from the config's. Name the file in the config or pass --standards, and put a "
            "what-if on one standard in the scenario's policy."
        )

    if baseline is not None and world is not None and baseline.world != world:
        raise ConfigError("scenario baseline and world disagree")
    base = baseline or SimulationConfig(world=world or WorldConfig())
    disruptions = document.pop("disruptions", [])
    name = document.pop("name", Path(path).stem)
    policy = document.pop("policy", {})
    if document:
        unknown = ", ".join(sorted(document))
        raise ConfigError(f"unknown scenario key(s): {unknown} (expected name/policy/disruptions)")
    if not isinstance(policy, dict):
        raise ConfigError("scenario 'policy' must be an object")

    cfg = replace(
        base,
        name=str(name),
        policy=_overlay(base.policy, policy, "policy."),
        disruptions=_disruptions(disruptions, "disruptions"),
    )
    return with_explicit_times(cfg, _times_set(policy))


def config_json(cfg: SimulationConfig) -> dict:
    """The full effective configuration, for provenance in the bundle."""
    return {
        "name": cfg.name,
        "world": asdict(cfg.world),
        "policy": asdict(cfg.policy),
        "disruptions": [asdict(d) for d in cfg.disruptions],
    }
