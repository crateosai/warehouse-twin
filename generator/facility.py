"""Facility geometry — every location, the travel graph, and the layout as data.

Builds every ``Location`` with a world position, and the navigation graph that task
routing walks. The app never recomputes any of this: positions arrive in
``master.json`` and paths arrive baked into motion events, so the rendered route and the
travel time are the same number by construction.

Coordinates: right-handed, Y up, metres. Origin (0,0,0) at the SW building corner.
  x = east (0 -> 180), z = north (0 -> 90), y = height (0 -> 12).

The constants below are the *standard* building. A site profile replaces
them before the facility is built — ``use_profile`` — so one run describes one building
and every flow keeps reading ``fac_mod.X`` at call time. The app draws what
``layout_json`` carries in the bundle; it keeps no copy of these numbers.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import asrs_plan
import config
from station_geometry import PackStandoffParams, offset as pack_stand_offset
from routing import NavGraph, Segment

# --------------------------------------------------------------------------------------
# Constants — the standard profile; ``use_profile`` replaces them
# --------------------------------------------------------------------------------------

BUILDING_SIZE = (180.0, 12.0, 90.0)

DOCK_IN = {"count": 8, "x_start": 10.0, "x_step": 8.0, "z": 0.0}
DOCK_OUT = {"count": 8, "x_start": 112.0, "x_step": 8.0, "z": 0.0}

RECEIVING = {"zone": "R1", "x": (6.0, 54.0), "z": (8.0, 24.0), "cols": 12, "rows": 4}
#: Pack sits *off* the front corridor, not on it. With benches on z=16 the corridor ran
#: straight through the stations and every machine crossing the building drove through
#: them. A pack station is a dead end you pull into.
PACK = {"zone": "PK", "xs": (64.0, 74.0, 84.0, 94.0), "z": 19.5}

#: Bench footprint, metres. The renderer used to own this number alone, which is how a
#: charge bay came to be placed inside bench 4: the only description of how much floor a
#: bench occupies lived in the file that draws it, so the file that *places* things could
#: not consult it. Furniture dimensions are layout facts and belong here.
PACK_BENCH_SIZE = (4.5, 1.0, 2.2)

#: Bench top. Work at a pack station happens on the bench, not on the floor beside it.
PACK_BENCH_TOP = 1.0

#: Footprint of the pallet stand that a build pallet occupies, metres.
PACK_BUILD_SIZE = (1.2, 1.0)

#: How far off the bench centreline a packer stands. The bench is 2.2 m deep, so standing
#: on its position put the packer inside the furniture. At 1.9 m the packer stood in
#: the front corridor's westbound lane, and jacks
#: keeping right past the pack line clipped all four packers. The rule is the shared
#: `stations.pack-standoff` filler that imported replays use: half the bench depth
#: plus a standoff, here 0.55 m, which is the 1.65 m this building has always used.
PACK_STAND_DZ = pack_stand_offset(PACK_BENCH_SIZE, PackStandoffParams(standoff_m=0.55))
#: Outbound staging for case-pick and bulk pallets, in front of the shipping doors and
#: *clear of the sorter*, which owns z 10..28. Widening it into the sorter's footprint
#: parked staged pallets underneath the discharge lanes.
#:
#: Sized from the measured peak (128) with headroom: 50 x 3 = 150. The peak is checked
#: by test rather than trusted to this comment — the mix has changed under it twice.
#: North of the dock corridor (z=6), never straddling it: the band used to span 1.5-9.5,
#: which put the corridor through the middle of the lanes and every loader through the
#: Lane pitch must let a 1.15 m jack drive between lanes: at 60 columns the pitch was
#: 1.25 m and machines clipped each other reaching adjacent lanes. 40 x 4 = 160 lanes at
#: 1.9 m pitch, against a measured peak of 128.
#: staged pallets. 40 x 4 = 160 lanes: a carrier band must cover its worst fill-to-fetch
#: dwell — a chunk's lanes stay occupied from staging until the trailer's loader lifts
#: each pallet, which spans the chunk fill plus the trailer's docking.
STAGE = {"zone": "SS", "x": (100.0, 175.0), "z": (6.9, 10.4), "cols": 40, "rows": 4}

STORAGE = {
    "zone": "PR",
    # 24 back-to-back blocks on a 6.5 m pitch gives a 4.1 m aisle — a working wide aisle.
    # The spec's 12 blocks at 13 m left aisles over ten metres across, which reads as empty
    # floor rather than a warehouse; halving the pitch fills the same span with twice the
    # racking and aisles a counterbalance truck actually needs.
    "aisle_count": 24,
    "x0": 20.0,
    "pitch": 6.5,
    "z": (30.0, 80.0),
    "faces_per_aisle": 30,
    "reserve_levels": (1, 2, 3),
    "level_height": 2.4,
    "bay_width": 2.7,
    "bay_depth": 1.2,
    "aisle_width": 3.6,
    "bulk_aisles": (22, 23),
}

#: The yard stands well clear of the building: a tractor and trailer is over sixteen metres
#: long and needs room to swing, and parked trailers must not sit in the road that docking
#: traffic uses. The road runs east-west; the parking row is behind it.
YARD = {
    "z": (-72.0, -6.0),
    "slot_count": 16,
    "slot_spacing": 9.5,
    "slot_x0": 18.0,
    "slot_z": -56.0,
    "gate": (90.0, -66.0),
    #: Half-width of the gate lane, kept clear of parking. The lane from the gate runs north
    #: through the parking row, and the bay pitch put it 4 m from the centre of one bay and
    #: 0.75 m inside its painted lines: a rig parked there stood in the path of every truck
    #: turning between the gate and the road, and the harness counted it hit nine times in
    #: a day. A rig turning off the lane on a 13 m corner sweeps that far either side, so no
    #: bay is built whose centre is nearer the gate than this.
    "gate_throat": 13.0,
}


def yard_bay_xs() -> list[tuple[int, float]]:
    """(pitch index, x) of every parking bay: the row's positions, less the gate lane."""
    xs = [(i, YARD["slot_x0"] + i * YARD["slot_spacing"]) for i in range(YARD["slot_count"])]
    return [(i, x) for i, x in xs if abs(x - YARD["gate"][0]) >= YARD["gate_throat"]]

#: The through road trailers use between gate, parking row and dock approaches.
#:
#: The apron was too shallow to manoeuvre in. The road sat 5 m off the dock frontage lane,
#: so joining the apron was a lane change with no room — a rig took it at a 1.7 m radius —
#: and the parking row sat close enough that a 16 m rig backed into a bay stuck its nose
#: into the road. Both are now given the depth the vehicle actually needs.
YARD_ROAD_Z = -34.0

# Speeds moved to config.PhysicsConfig and travel in meta.params — the renderer reads
# them from the bundle, so they are data, not a mirrored constant.



#: How far past a parking bay a rig pulls before reversing into it, along the yard road.
BAY_APPROACH_DX = 13.0



#: How far along the road, toward the gate, a departing rig's first leg carries it. The
#: junction is offset rather than square off the door so the pull-off leg *finishes* the
#: turn onto the road; ending it square meant the next leg began 90 degrees away from the
#: heading the last one ended on, and the rig snapped round on the spot at the boundary.
ROAD_TURN_DX = 10.0

FACES_PER_SIDE = STORAGE["faces_per_aisle"] // 2

#: Blocks whose floor faces are picked at the each/unit level; the rest are case faces.
EACH_PICK_AISLES = tuple(range(0, 14))
CASE_PICK_AISLES = tuple(range(14, 22))

#: Bumped whenever the layout's *interpretation* changes without its constants changing,
#: so a bundle generated against the old geometry is rejected rather than silently
#: replayed into a building that no longer matches it.
LAYOUT_REVISION = 32

#: Racking is arranged in back-to-back blocks with the travel aisles between them, which
#: is how a pallet-rack warehouse is actually laid out. Each block at ``rack_block_x(i)``
#: is two runs sharing a back, so its picking faces are on the *outside* — half a bay-depth
#: either side of the block centreline.
#:
#: The earlier layout put both faces of a block either side of a 3.6 m slot and left 7 m of
#: dead floor between blocks: lift trucks squeezed down the narrow slot while the space
#: that should have been the aisle sat empty.
#: A face position is the *aisle-facing surface* of its rack run, which is where the
#: operator stands. Putting it at the middle of the run would leave every picker standing
#: half a bay inside the racking.
#: Clearance between the rack's front surface and where an operator stands to pick from
#: it. Without it a picker's body is drawn half inside the racking, and idle equipment
#: parks in the rack rather than in the aisle.
STAND_CLEARANCE = 0.8

FACE_OFFSET = STORAGE["bay_depth"] + STAND_CLEARANCE

#: Travel corridors. Actors walk these; the spur from a corridor to a face is the only
#: off-corridor movement, which is what keeps pickers out of the racking.
DOCK_CORRIDOR_Z = 6.0
FRONT_CORRIDOR_Z = 16.0
#: The mid cross-aisle. Two metres further north than it used to be, which is what gives
#: the pack bay the depth it needs: a station is a corridor, a packer, a bench, a tote
#: buffer and an induct stacked between two lanes, and at z=26 the last of those had to
#: sit inside the corridor's own keep-right lane. Pickers delivering totes were then
#: standing in through-traffic, which is where the pack area's collisions came from.
MID_CORRIDOR_Z = 28.0
NORTH_CORRIDOR_Z = 84.0
STAGE_CORRIDOR_Z = 11.0

#: Battery-charging bays. Powered MHE goes back to one when it has nothing to do, which is
#: what a real DC does — equipment does not stop in the aisle it happened to finish in.
#:
#: Two banks: the main row along the north wall behind the racking, off the head of every
#: travel aisle, and a smaller one behind the dock for the loaders that never leave the
#: ship end. Between them there is one bay per powered unit on the roster, so a bay is a
#: unit's *assigned* position rather than a space it competes for — which is both how a
#: charge bank is actually run and the reason two units can never park on top of each
#: other. If the roster grows past the bank, ``assign_bays`` says so rather than doubling
#: up silently.
CHARGE_NORTH = {"z": 87.0, "x0": 20.0, "step": 2.9, "count": 53}
#: The dock bank starts east of the pack row, in front of the outbound doors its loaders
#: actually work. It used to start at x=96 — inside pack bench 4 — so bay 1 was furniture
#: placed on top of furniture and a loader spent three and a half hours a day parked in
#: the pack station. `layout_conflicts` now refuses that building outright.
CHARGE_DOCK = {"z": 21.0, "x0": 112.0, "step": 2.4, "count": 10}

#: How far the bank's approach lane sits in front of the bays. Each bay then hangs off that
#: lane on its own short spur, so a unit always arrives *along* the spur — nose-in, long
#: axis across the bank, neighbours clear at the bay pitch.
#:
#: Without the spurs, a bay attached to whatever corridor happened to be nearest, and the
#: parked orientation was an accident of the surrounding geometry: the dock bank's last two
#: bays snapped to the dock-door vertical at x=120 and parked broadside, so a 2.4 m unit
#: lay across a 2.4 m pitch and overlapped its neighbour for 3,063 of 4,321 sampled
#: instants — 37% of every collision left in the building.
CHARGE_LANE_GAP = 3.0

LocationType = Literal[
    "DOCK_IN",
    "DOCK_OUT",
    "RECEIVING",
    "BULK_RESERVE",
    "RACK_RESERVE",
    "CASE_PICK",
    "EACH_PICK",
    "PACK",
    "PACK_INDUCT",
    "PACK_STAND",
    "PACK_BUILD",
    "STAGE",
    "STAGE_STAND",
    "YARD_SLOT",
    "GATE",
    "CHARGE",
    # A robot pick module and its front end.
    "AMR_PICK_STAND",
    "AMR_STATION",
    "AMR_STATION_STAND",
    "AMR_QUEUE",
    "SORT_STAND",
    "SORT_PALLET",
    # A tote shuttle module: the system as one location, its goods-to-person and
    # decant stations, and the spot a decant station's pallet is set down on.
    "ASRS_STORAGE",
    "GTP_STATION",
    "DECANT_STATION",
    "DECANT_PALLET",
    # Where a pick cart stands between tours (the cart building), and the second
    # place at a bay a cart can stand to pick it, where two carts work a bay.
    "CART_PARK",
    "CART_STAND",
]


@dataclass(frozen=True)
class Location:
    id: str
    type: str
    zone: str
    pos: tuple[float, float, float]
    level: int | None = None
    stack_max: int | None = None
    aisle: int | None = None

    def to_json(self) -> dict:
        out: dict = {
            "id": self.id,
            "type": self.type,
            "zone": self.zone,
            "pos": [round(v, 2) for v in self.pos],
        }
        if self.level is not None:
            out["level"] = self.level
        if self.stack_max is not None:
            out["stackMax"] = self.stack_max
        if self.aisle is not None:
            out["aisle"] = self.aisle
        return out


@dataclass
class Facility:
    locations: dict[str, Location] = field(default_factory=dict)
    graph: NavGraph = field(default_factory=NavGraph)

    def add(self, loc: Location) -> Location:
        if loc.id in self.locations:
            raise ValueError(f"duplicate location id: {loc.id}")
        self.locations[loc.id] = loc
        return loc

    def by_type(self, *types: str) -> list[Location]:
        wanted = set(types)
        return [loc for loc in self.locations.values() if loc.type in wanted]

    def pos(self, loc_id: str) -> tuple[float, float, float]:
        return self.locations[loc_id].pos


def dock_in_x(index: int) -> float:
    return DOCK_IN["x_start"] + index * DOCK_IN["x_step"]


def dock_out_id(index: int) -> str:
    return f"DO-{index + 1:02d}"


def dock_out_x(index: int) -> float:
    return DOCK_OUT["x_start"] + index * DOCK_OUT["x_step"]


def rack_block_x(aisle: int) -> float:
    """Centreline of a back-to-back rack block."""
    return STORAGE["x0"] + aisle * STORAGE["pitch"]


def travel_aisle_xs() -> list[float]:
    """Centrelines of the drivable aisles, one between every pair of rack blocks."""
    pitch = STORAGE["pitch"]
    first = STORAGE["x0"] - pitch / 2
    return [first + j * pitch for j in range(STORAGE["aisle_count"] + 1)]


def is_bulk_aisle(aisle: int) -> bool:
    return aisle in STORAGE["bulk_aisles"]


def face_z(face_index: int, faces_per_side: int | None = None) -> float:
    # Read at call time, not bound as a default: a profile changes the face count.
    z0, z1 = STORAGE["z"]
    step = (z1 - z0) / (faces_per_side or FACES_PER_SIDE)
    return z0 + step * (face_index + 0.5)


def face_id(aisle: int, side: str, face: int, level: int) -> str:
    return f"A{aisle:02d}{side}{face:02d}-L{level}"


def bulk_id(aisle: int, side: str, block: int) -> str:
    return f"BLK{aisle:02d}{side}{block:02d}"


# --------------------------------------------------------------------------------------
# Site profiles and the building's outline
# --------------------------------------------------------------------------------------

#: Where the named profiles live, one JSON file each.
PROFILES_DIR = Path(__file__).resolve().parent / "profiles"

#: The profile the module constants currently describe.
PROFILE = "standard"

#: Rectangles cut out of the back of the building, each ``(x0, x1, z0)``: the floor between
#: x0 and x1 north of z0 is outside. This is how a building gets a shape that is not a box —
#: an L, a U, a T — without moving anything in front of the storage, where every flow was
#: tuned: the dock face, staging, receiving and pack keep their geometry, and a notch only
#: shortens the racking behind them. An edge sits on a rack block's centreline, so the
#: travel aisle beside it reaches both pieces of the north cross-aisle.
NOTCHES: tuple[tuple[float, float, float], ...] = ()

#: How far the north cross-aisle and the charge bank stand off the back wall, and how far
#: the racking stops short of it. The standard building's 84, 87 and 80 against a 90 m wall.
NORTH_SETBACK = 6.0
CHARGE_SETBACK = 3.0
RACK_SETBACK = 10.0

#: A collaborative robot pick module, when the profile declares one; None in every
#: other building. Its rack blocks alternate pick aisles with reserve aisles, the way a robot
#: zone is racked: each block has a pick side of people-height shelving, dense with slots
#: and nothing stored overhead, and a reserve side of pallet positions worked from the next
#: aisle over. Cross-aisles cut every pick aisle into sections, one associate's zone each,
#: and the first bay row gives way to an apron for the stations the robots work from.
AMR_MODULE: dict | None = None

#: A tote shuttle module with goods-to-person stations, when the profile declares
#: one; None in every other building. It takes the floor of its rack blocks whole: a
#: structure of shuttle aisles with a lift pair at the front of each, a tote loop between the
#: lifts and the stations along its front, and decant beside it. Its cartons leave on the
#: same takeaway belt, to the same sort and build area, as a robot module's. ``plan`` is the
#: module's own geometry (``asrs_plan``).
ASRS_MODULE: dict | None = None

#: Rack blocks that hold pallet reserve and nothing else, on both sides.
RESERVE_AISLES: tuple[int, ...] = ()

#: Where a slot sits on its shelf: centred on each of the shelving levels the renderer draws
#: (decks every 0.42 m from 0.08 m), so a pick reaches to the level it says.
AMR_SHELF_Y = (0.28, 0.70, 1.12, 1.54, 1.96)

#: Every constant a profile can replace, as the standard building has it. ``use_profile``
#: starts from these each time, so switching profiles never inherits the last one's shape.
_STANDARD: dict = {}


def _snapshot_standard() -> None:
    import copy

    names = (
        "BUILDING_SIZE", "DOCK_IN", "DOCK_OUT", "STAGE", "STORAGE", "YARD", "FACES_PER_SIDE",
        "EACH_PICK_AISLES", "CASE_PICK_AISLES", "NORTH_CORRIDOR_Z", "CHARGE_NORTH", "CHARGE_DOCK",
        "PROFILE", "NOTCHES", "PACK", "PACK_INDUCT", "PACK_STAND_XS", "AMR_MODULE", "RESERVE_AISLES",
        "ASRS_MODULE",
    )
    _STANDARD.update({name: copy.deepcopy(globals()[name]) for name in names})


def load_profile(name: str) -> dict:
    path = PROFILES_DIR / f"{name}.json"
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in PROFILES_DIR.glob("*.json")))
        raise LayoutError(f"unknown site profile '{name}' (known: {known})")
    return {"name": name, **json.loads(path.read_text())}


def use_profile(profile: dict | str | None) -> None:
    """Replace the module constants with the building a site profile describes.

    A profile is a handful of numbers — rack blocks, faces per aisle, doors each side, and
    notches cut from the back — and everything else follows from them by the rules the
    standard building was laid out with: the building is as wide as its racking, the
    outbound doors and staging sit at the east end in front of the dock charge bank, the
    yard's parking row and gate span the frontage. The standard profile reproduces the
    standard building exactly. One run builds one building, so module state is the scope a
    layout already has; a threaded layout object would touch every flow for no behaviour.
    """
    import copy

    if not _STANDARD:
        _snapshot_standard()
    if isinstance(profile, str):
        profile = load_profile(profile)
    profile = dict(profile or {})
    g = globals()
    for name, value in _STANDARD.items():
        g[name] = copy.deepcopy(value)

    known = {
        "name", "label", "aisles", "facesPerAisle", "dockIn", "dockOut", "dockBays", "packStations", "notches",
        "amrModule", "reserveAisles", "asrsModule",
    }
    unknown = sorted(set(profile) - known)
    if unknown:
        raise LayoutError(f"profile has unknown keys: {', '.join(unknown)}")

    aisles = int(profile.get("aisles", STORAGE["aisle_count"]))
    faces = int(profile.get("facesPerAisle", STORAGE["faces_per_aisle"]))
    # Faces come three to ten metres, so a multiple of six keeps every wall on a whole metre.
    if aisles < 24 or faces < 30 or faces % 6:
        raise LayoutError("a profile needs at least 24 rack blocks and 30+ faces per aisle, a multiple of 6")
    step = (STORAGE["z"][1] - STORAGE["z"][0]) / FACES_PER_SIDE
    width = STORAGE["x0"] + (aisles - 1) * STORAGE["pitch"] + 10.5
    z1 = STORAGE["z"][0] + (faces // 2) * (STORAGE["z"][1] - STORAGE["z"][0]) / FACES_PER_SIDE
    depth = z1 + RACK_SETBACK

    g["PROFILE"] = profile.get("name", "standard")
    g["BUILDING_SIZE"] = (width, BUILDING_SIZE[1], depth)
    DOCK_IN["count"] = int(profile.get("dockIn", DOCK_IN["count"]))
    DOCK_OUT["count"] = int(profile.get("dockOut", DOCK_OUT["count"]))
    DOCK_OUT["x_start"] = width - 12.0 - DOCK_OUT["x_step"] * (DOCK_OUT["count"] - 1)
    if dock_in_x(DOCK_IN["count"] - 1) + 16.0 > DOCK_OUT["x_start"]:
        raise LayoutError("inbound and outbound doors overlap: widen the building or drop doors")
    STAGE["x"] = (DOCK_OUT["x_start"] - 12.0, width - 5.0)
    STAGE["cols"] = round(40 * (STAGE["x"][1] - STAGE["x"][0]) / 75)
    STORAGE["aisle_count"] = aisles
    STORAGE["faces_per_aisle"] = faces
    STORAGE["z"] = (STORAGE["z"][0], z1)
    STORAGE["bulk_aisles"] = (aisles - 2, aisles - 1)
    g["FACES_PER_SIDE"] = faces // 2
    g["EACH_PICK_AISLES"] = tuple(range(0, aisles - 10))
    g["CASE_PICK_AISLES"] = tuple(range(aisles - 10, aisles - 2))
    YARD["slot_count"] = math.floor((width - 19.5 - YARD["slot_x0"]) / YARD["slot_spacing"] + 1e-9) + 1
    YARD["gate"] = (width / 2, YARD["gate"][1])
    g["NORTH_CORRIDOR_Z"] = depth - NORTH_SETBACK
    CHARGE_DOCK["x0"] = DOCK_OUT["x_start"]
    # Pack stations on the same 10 m pitch, each with its induct in front and a stand in
    # every gap: a bigger site packs on more benches, not faster ones.
    stations = int(profile.get("packStations", len(PACK["xs"])))
    PACK["xs"] = tuple(PACK["xs"][0] + 10.0 * i for i in range(stations))
    PACK_INDUCT["xs"] = PACK["xs"]
    g["PACK_STAND_XS"] = tuple(PACK_STAND_XS[0] + 10.0 * i for i in range(stations + 1)) if stations else ()
    CHARGE_DOCK["count"] = int(profile.get("dockBays", CHARGE_DOCK["count"]))

    notches = []
    for notch in profile.get("notches", ()):
        x0 = rack_block_x(notch["fromAisle"]) if "fromAisle" in notch else 0.0
        x1 = rack_block_x(notch["toAisle"]) if "toAisle" in notch else width
        z0 = depth - float(notch["depth"])
        if not (x0 < x1 and STORAGE["z"][0] + RACK_SETBACK + 6 * step <= z0 < depth):
            raise LayoutError(f"notch {notch} leaves no racking behind the pack line")
        notches.append((x0, x1, z0))
    g["NOTCHES"] = tuple(sorted(notches))
    CHARGE_NORTH["z"] = depth - CHARGE_SETBACK
    CHARGE_NORTH["count"] = len(north_bays())
    _use_asrs_module(profile, aisles)
    _use_amr_module(profile, aisles)


def _use_amr_module(profile: dict, aisles: int) -> None:
    """The robot module and the reserve-only blocks a profile declares."""
    g = globals()
    module = profile.get("amrModule")
    if module is not None:
        known = {"fromAisle", "toAisle", "sections", "apronBays", "pickLevels", "slotsPerLevel", "stations", "sortLanes"}
        if unknown := sorted(set(module) - known):
            raise LayoutError(f"amrModule has unknown keys: {', '.join(unknown)}")
        lo, hi = int(module["fromAisle"]), int(module["toAisle"])
        sections, apron = int(module.get("sections", 3)), int(module.get("apronBays", 1))
        levels, slots = int(module.get("pickLevels", 4)), int(module.get("slotsPerLevel", 6))
        bays, spare = divmod(FACES_PER_SIDE - apron - (sections - 1), sections)
        if not (0 <= lo < hi < aisles - 2) or (hi - lo) % 2 == 0:
            raise LayoutError("an amrModule spans an even number of rack blocks, clear of bulk")
        if spare or bays < 2:
            raise LayoutError(f"{FACES_PER_SIDE} bays a side do not split into {sections} equal sections")
        if not 1 <= levels <= len(AMR_SHELF_Y) or not 1 <= slots <= 9:
            raise LayoutError("an amrModule has 1 to 5 pick levels and 1 to 9 slots a level")
        if any(x0 < rack_block_x(hi) + STORAGE["bay_depth"] and rack_block_x(lo) - STORAGE["bay_depth"] < x1
               for x0, x1, _ in NOTCHES):
            raise LayoutError("an amrModule cannot sit under a notch")
        g["AMR_MODULE"] = {
            "blocks": (lo, hi), "sections": sections, "apron": apron, "bays": bays,
            "levels": levels, "slots": slots,
            "stations": int(module.get("stations", 4)), "sort_lanes": int(module.get("sortLanes", 5)),
        }
        g["EACH_PICK_AISLES"] = tuple(range(lo, hi + 1))
        # Its front end must fit in front of it: refuse the profile now rather than the run.
        amr_sort_lanes()
    reserve = profile.get("reserveAisles")
    if reserve is not None:
        lo, hi = int(reserve["fromAisle"]), int(reserve["toAisle"])
        blocks = set(range(lo, hi + 1))
        if blocks & set(EACH_PICK_AISLES) or not blocks <= set(range(aisles - 2)):
            raise LayoutError("reserveAisles overlap the pick blocks or the bulk aisles")
        if any(in_asrs_module(a) for a in blocks):
            raise LayoutError("reserveAisles overlap the shuttle module")
        g["RESERVE_AISLES"] = tuple(sorted(blocks))
        g["CASE_PICK_AISLES"] = tuple(a for a in CASE_PICK_AISLES if a not in blocks)


def _use_asrs_module(profile: dict, aisles: int) -> None:
    """The shuttle module a profile declares."""
    module = profile.get("asrsModule")
    if module is None:
        return
    if profile.get("amrModule") is not None:
        raise LayoutError("a building has a robot module or a shuttle module, not both")
    known = {"fromAisle", "toAisle", "aisles", "levels", "positions", "stations", "decantStations", "sortLanes"}
    if unknown := sorted(set(module) - known):
        raise LayoutError(f"asrsModule has unknown keys: {', '.join(unknown)}")
    lo, hi = int(module["fromAisle"]), int(module["toAisle"])
    if not (0 <= lo < hi < aisles - 2):
        raise LayoutError("an asrsModule spans rack blocks clear of bulk")
    half = STORAGE["bay_depth"]
    if any(x0 < rack_block_x(hi) + half and rack_block_x(lo) - half < x1 for x0, x1, _ in NOTCHES):
        raise LayoutError("an asrsModule cannot sit under a notch")
    xs = travel_aisle_xs()
    try:
        plan = asrs_plan.plan(
            xs[lo], xs[hi + 1], STORAGE["z"][0], STORAGE["z"][1],
            aisles=int(module.get("aisles", 6)), levels=int(module.get("levels", 20)),
            positions=int(module.get("positions", 80)), stations=int(module.get("stations", 6)),
            decant=int(module.get("decantStations", 4)),
        )
    except asrs_plan.PlanError as error:
        raise LayoutError(str(error)) from error
    g = globals()
    g["ASRS_MODULE"] = {"blocks": (lo, hi), "sort_lanes": int(module.get("sortLanes", 5)), "plan": plan}
    # Nothing is picked from a shelf in this building: every each comes out of the system.
    g["EACH_PICK_AISLES"] = ()
    g["CASE_PICK_AISLES"] = tuple(a for a in CASE_PICK_AISLES if not lo <= a <= hi)
    # Its front end must fit in front of it: refuse the profile now rather than the run.
    amr_sort_lanes()


def in_asrs_module(aisle: int) -> bool:
    return ASRS_MODULE is not None and ASRS_MODULE["blocks"][0] <= aisle <= ASRS_MODULE["blocks"][1]


def front_module() -> dict | None:
    """The module whose cartons leave on the takeaway belt: a robot module, or a shuttle
    module. The belt, the sorter and the sort and build area are the same in front of either."""
    return AMR_MODULE if AMR_MODULE is not None else ASRS_MODULE


#: The shuttle system as the building knows it: one location.
ASRS_STORAGE_ID = "ASRS-01"
#: How far inside its module's east aisle a shuttle module's belt crosses the main aisle: a
#: lift truck's reach, half the belt, and the margin the robot module's crossing has.
ASRS_CROSSING_INSET = 2.75
#: The belt's head stands this far west of a shuttle module's first station.
ASRS_BELT_HEAD = 1.6


def gtp_station_id(index: int) -> str:
    return f"GTP-{index + 1}"


def decant_station_id(index: int) -> str:
    return f"DEC-{index + 1}"


def decant_pallet_id(index: int) -> str:
    return f"DEC-{index + 1}-PAL"


def gtp_staffed(operators: int) -> list[int]:
    """Which stations a roster of so many operators works: the easternmost first, which are
    the first a tote from any lift reaches on the loop."""
    stations = len(ASRS_MODULE["plan"]["station_xs"])
    return sorted(range(stations - 1, stations - 1 - operators, -1))


# -- the robot module -----------------------------------------------------


def amr_sections() -> tuple[list[list[int]], list[int]]:
    """The module's bays as sections of face indices, and the face indices of its cross-aisles."""
    m = AMR_MODULE
    sections, gaps, f = [], [], m["apron"]
    for s in range(m["sections"]):
        sections.append(list(range(f, f + m["bays"])))
        f += m["bays"]
        if s < m["sections"] - 1:
            gaps.append(f)
            f += 1
    return sections, gaps


def in_amr_module(aisle: int) -> bool:
    return AMR_MODULE is not None and AMR_MODULE["blocks"][0] <= aisle <= AMR_MODULE["blocks"][1]


def amr_pick_side(aisle: int, side: str) -> bool:
    """Whether this side of a module block faces a pick aisle; the other faces reserve.

    Walkway j runs between blocks j - 1 and j, so a block's west side faces walkway ``aisle``
    and its east side walkway ``aisle + 1``; counted from the module's first block, the odd
    walkways are pick aisles and the even ones reserve, so the module starts and ends on
    reserve and every block is pick on one side and reserve on the other.
    """
    walkway = aisle if side == "W" else aisle + 1
    return (walkway - AMR_MODULE["blocks"][0]) % 2 == 1


def amr_pick_walkways() -> list[int]:
    lo, hi = AMR_MODULE["blocks"]
    return [w for w in range(lo, hi + 2) if (w - lo) % 2 == 1]


def amr_slot_id(aisle: int, side: str, face: int, shelf: int, slot: int) -> str:
    """A shelf slot; its bay, the robot's stopping point, is the part before ``-S``."""
    return f"A{aisle:02d}{side}{face:02d}-S{shelf}{slot}"


def amr_bay_span(face: int) -> tuple[float, float]:
    step = (STORAGE["z"][1] - STORAGE["z"][0]) / FACES_PER_SIDE
    return face_z(face) - step / 2, face_z(face) + step / 2


def amr_runs() -> list[tuple[float, float]]:
    """The module's racking between its cross-aisles, as z extents: one run per section."""
    sections, _ = amr_sections()
    return [(amr_bay_span(faces[0])[0], amr_bay_span(faces[-1])[1]) for faces in sections]


def amr_cross_zs() -> list[float]:
    """Where the module's cross-aisles run, along the middle of each removed bay row."""
    return [face_z(f) for f in amr_sections()[1]]


def amr_extent() -> tuple[float, float, float, float]:
    """The module's floor, aisle centreline to aisle centreline: x0, x1, z0, z1."""
    lo, hi = front_module()["blocks"]
    xs = travel_aisle_xs()
    return xs[lo], xs[hi + 1], STORAGE["z"][0], STORAGE["z"][1]


def back_z(x: float) -> float:
    """How far north the building runs at ``x``: the back wall, or a notch's front edge."""
    z = BUILDING_SIZE[2]
    for x0, x1, nz in NOTCHES:
        if x0 - 1e-6 <= x <= x1 + 1e-6:
            z = min(z, nz)
    return z


def back_runs() -> list[tuple[float, float, float]]:
    """The back wall as ``(x0, x1, z)`` runs of one depth, west to east."""
    width = BUILDING_SIZE[0]
    cuts = sorted({0.0, width, *(c for n in NOTCHES for c in n[:2])})
    runs: list[tuple[float, float, float]] = []
    for a, b in zip(cuts, cuts[1:]):
        z = back_z((a + b) / 2)
        if runs and runs[-1][2] == z:
            runs[-1] = (runs[-1][0], b, z)
        else:
            runs.append((a, b, z))
    return runs


def outline() -> list[tuple[float, float]]:
    """The building's footprint, a closed rectilinear polygon: the dock face on z = 0 from
    the south-west corner east, then the back wall west, stepping round every notch."""
    width = BUILDING_SIZE[0]
    points = [(0.0, 0.0), (width, 0.0)]
    for x0, x1, z in reversed(back_runs()):
        points += [(x1, z), (x0, z)]
    out: list[tuple[float, float]] = []
    for p in points:
        if not out or out[-1] != p:
            out.append(p)
    return out


def inside(x: float, z: float, eps: float = 1e-6) -> bool:
    """Whether a floor point is inside the building's walls."""
    return -eps <= x <= BUILDING_SIZE[0] + eps and -eps <= z <= back_z(x) + eps


def north_corridors() -> list[tuple[float, float, float]]:
    """The north cross-aisle, ``(x_lo, x_hi, z)`` per run of the back wall.

    Where the wall steps, the shallower run's aisle carries on to the travel aisle just past
    the step and the deeper run's stops at it, so that travel aisle — which reaches the
    deeper one — joins the two. Everything north of the racking stays one network.
    """
    half = STORAGE["pitch"] / 2
    runs = back_runs()
    out = []
    for i, (a, b, z) in enumerate(runs):
        lo = 4.0 if i == 0 else a - half if runs[i - 1][2] > z else a + half
        hi = BUILDING_SIZE[0] - 4.0 if i == len(runs) - 1 else b + half if runs[i + 1][2] > z else b - half
        out.append((lo, hi, z - NORTH_SETBACK))
    return out


def north_bays() -> list[tuple[float, float]]:
    """Charge bays along the back wall, each on the piece of cross-aisle that serves it."""
    bank, corridors, bays = CHARGE_NORTH, north_corridors(), []
    half = bank["step"] / 2
    i = 0
    while (x := bank["x0"] + i * bank["step"]) <= BUILDING_SIZE[0] - 9.2 + 1e-6:
        i += 1
        serving = [z for lo, hi, z in corridors if lo <= x - half and x + half <= hi]
        if serving:
            bays.append((x, max(serving) + NORTH_SETBACK - CHARGE_SETBACK))
    return bays


def block_top(aisle: int) -> float:
    """How far north a rack block runs: short of the back wall, or of a notch."""
    x = rack_block_x(aisle)
    half = STORAGE["bay_depth"]
    if not NOTCHES:
        return STORAGE["z"][1]
    return min(STORAGE["z"][1], min(back_z(x - half), back_z(x + half)) - RACK_SETBACK)


def faces_in_block(aisle: int) -> int:
    """Pick faces per side of a rack block: fewer where the back wall steps in."""
    step = (STORAGE["z"][1] - STORAGE["z"][0]) / FACES_PER_SIDE
    top = block_top(aisle)
    return sum(1 for f in range(FACES_PER_SIDE) if face_z(f) + step / 2 <= top + 1e-6)


# --------------------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------------------


def build_facility() -> Facility:
    """Emit every location and wire the navigation graph."""
    fac = Facility()
    _add_docks(fac)
    _add_receiving(fac)
    _add_pack(fac)
    _add_pack_build(fac)
    _add_stage(fac)
    _add_stage_stands(fac)
    _add_storage(fac)
    _add_yard(fac)
    _add_charge_bays(fac)
    _add_pack_induct(fac)
    _add_pack_stands(fac)
    _add_dock_approaches(fac)
    if AMR_MODULE is not None:
        _add_amr_front(fac)
    if ASRS_MODULE is not None:
        _add_asrs(fac)
    if config.active().policy.roster.robots > 0:
        _add_amr_fixtures(fac)
    if config.active().policy.roster.cart_pickers > 0:
        _add_cart_fixtures(fac)
    _build_graph(fac)
    problems = layout_conflicts(fac)
    if problems:
        raise LayoutError(
            "layout is not physically consistent:\n  " + "\n  ".join(sorted(problems))
        )
    return fac


def _add_docks(fac: Facility) -> None:
    """Dock doors sit in the wall plane itself.

    A trailer parked on a door has its rear doors at this point and its body outside in
    the yard, so the door position is the dock face — not a spot on the apron inside. The
    scene draws the frames at the same z, and freight handling happens at the door.
    """
    for i in range(DOCK_IN["count"]):
        fac.add(Location(f"DI-{i + 1:02d}", "DOCK_IN", "R1", (dock_in_x(i), 0.0, DOCK_IN["z"])))
    for i in range(DOCK_OUT["count"]):
        fac.add(Location(dock_out_id(i), "DOCK_OUT", "SS", (dock_out_x(i), 0.0, DOCK_OUT["z"])))


def _add_receiving(fac: Facility) -> None:
    x0, x1 = RECEIVING["x"]
    z0, z1 = RECEIVING["z"]
    cols, rows = RECEIVING["cols"], RECEIVING["rows"]
    for c in range(cols):
        for r in range(rows):
            x = x0 + (x1 - x0) * (c + 0.5) / cols
            z = z0 + (z1 - z0) * (r + 0.5) / rows
            fac.add(Location(f"R1-{c + 1:02d}{r + 1:02d}", "RECEIVING", "R1", (x, 0.0, z)))


#: Carton positions in each divert lane.
#: Outbound staging is floor-loaded, one pallet high.
#:
#: It was three levels deep, and freight ships in readiness order rather than in stack
#: order — so the pallet on the floor left first and the two above it hung in mid-air for
#: the rest of the day. Stacking a staging lane is also not what a DC does: you load a
#: trailer in sequence, so you keep the sequence reachable.
STAGE_LEVELS = 1
STAGE_LEVEL_HEIGHT = 1.25

#: Waiting positions in front of each pack station, as a grid rather than a single file.
#:
#: The surge is legible only if the backlog is a real place in the data — the scene must
#: never invent a position for a waiting tote. At peak the queue runs ~50 deep, and a
#: single-file lane that long would be sixty metres of conveyor; a real DC accumulates
#: that in a buffer in front of the station. Index order is nearest row first, so a tote
#: still joins at the back and works forward.
#: Where pickers hand completed totes to the pack takeaway: a drop line of induct
#: stations in the gaps between the queue grids, one grid-width off the mid corridor so
#: the hand-off happens *inside* the pack zone rather than in the driving lane. A single
#: central induct put all 26 pickers through one point on the corridor — a pile-up, and
#: it was the pack area's own harness cluster (1,812 overlaps) within one regeneration.
#: Pickers use whichever induct is nearest to where their tour ended; conveyance from any
#: induct to any station's queue is the takeaway's job, exactly as with a real conveyor.
#: One induct per station, directly in front of it. The drop line sat in the grid gaps
#: while the packing station was chosen *after* delivery, so only a third of totes were
#: dropped anywhere near the station that packed them. The station is decided before the
#: picker leaves the floor now, and the drop-off is that station's own induct.
PACK_INDUCT = {"xs": (64.0, 74.0, 84.0, 94.0), "z": 24.5}

#: The tote buffer sits *behind* the bench, between the induct and the station, so a pack
#: station is worked north-to-south: totes land at the induct off the mid corridor, wait
#: behind the bench, come onto the bench, and finished cartons go to the build stand in
#: front. The buffer used to run southward from the bench across the front corridor — eight
#: rows deep, so six of them lay in the through lane and the waiting totes were literally
#: in the traffic. Depth is what forced that: 64 spots is a backlog this line has not had
#: since pack became a streaming simulator, and the measured peak is a fraction of it.
#: Two rows of eight against a measured peak of ten waiting totes.
PACK_QUEUE_COLS = 8
PACK_QUEUE_ROWS = 2
PACK_QUEUE_PITCH_X = 0.9
PACK_QUEUE_PITCH_Z = 1.1
#: Gap between the bench's back edge and the first buffer row.
PACK_QUEUE_GAP = 0.6


def _add_pack_induct(fac: Facility) -> None:
    for i, x in enumerate(PACK_INDUCT["xs"]):
        fac.add(Location(f"PACK-INDUCT-{i + 1}", "PACK_INDUCT", "PK", (x, 0.0, PACK_INDUCT["z"])))


#: Where a picker waits after handing a tote over.
#:
#: A dock has a service line in front of its lanes for exactly this reason, and pack needed
#: the same. Without it a picker who had just delivered was standing on the induct point the
#: next picker needed, so the rule became "leave a blocking point immediately" — and the only
#: place to leave *to* was the charge bank. That bought a 64-second round trip to the north
#: wall to cover a 30-second gap, 125 times per picker per day: more driving than the
#: standing it replaced, and enough to distort travel distance and the traffic map with it.
#:
#: Placed in the gaps between the inducts, so stepping aside is a few metres rather than a
#: journey.
PACK_STAND_XS = (59.0, 69.0, 79.0, 89.0, 99.0)


def _add_pack_stands(fac: Facility) -> None:
    for i, x in enumerate(PACK_STAND_XS):
        fac.add(Location(f"PK-STAND-{i + 1:02d}", "PACK_STAND", "PK", (x, 0.0, PACK_INDUCT["z"])))


def _add_amr_fixtures(fac: Facility) -> None:
    """Fixtures that come with a robot deployment, in a building with a robot module.

    One stand per pick bay, where the associate picking into a robot at that bay stands, and a
    home spot per robot in the apron. The stations, the belt and the sorter are the building's
    own (`_add_amr_front`). The building without robots has none of these, so its own day is
    unchanged byte for byte.
    """
    if AMR_MODULE is None:
        raise LayoutError("robots need a robot pick module: run a site profile that declares amrModule")
    rack_half = STORAGE["bay_depth"]
    bays: dict[str, Location] = {}
    for loc in fac.locations.values():
        if loc.type == "EACH_PICK" and in_amr_module(loc.aisle):
            bays.setdefault(amr_bay(loc.id), loc)
    for bay, loc in sorted(bays.items()):
        cx = rack_block_x(loc.aisle)
        sign = 1.0 if loc.pos[0] > cx else -1.0
        fac.add(Location(
            amr_pick_stand_id(bay), "AMR_PICK_STAND", loc.zone,
            (cx + sign * (rack_half + AMR_PICK_STAND_FROM_RACK), 0.0, loc.pos[2] + AMR_PICK_STAND_ALONG),
            aisle=loc.aisle,
        ))
    for i, (x, z) in enumerate(amr_home_points(config.active().policy.roster.robots)):
        fac.add(Location(amr_home_id(i), "CHARGE", "PR", (x, 0.0, z)))


#: Cart parking (the cart building): spots either side of each station's way out
#: through the apron, this far off its centreline, in rows from just behind the stations' row
#: to just short of the apron's corridor. A cart stands nose in to the lane it left by, and
#: carts in that lane and in the next station's queue lane pass clear of it.
CART_PARK_DX = 1.55
CART_PARK_ROWS = (4.0, 10.0)
#: Rows this far apart: a cart turning into its spot swings its tail through a little of the
#: lane behind it, and at a robot charger's 1.0 m that was the cart parked in the next row.
CART_PARK_PITCH = 1.5


def cart_park_id(index: int) -> str:
    return f"CART-PARK-{index + 1:02d}"


def cart_park_points(count: int) -> list[tuple[float, float]]:
    """A parking spot per cart: the row nearest the stations first, across every station's
    way out, so the carts start the day spread along the whole front."""
    z0 = STORAGE["z"][0]
    first, last = CART_PARK_ROWS
    rows = int(round((last - first) / CART_PARK_PITCH)) + 1
    lanes = sorted({amr_station_exit_x(x) for x in amr_station_xs()})
    spots = [
        (lane + side * CART_PARK_DX, z0 + first + r * CART_PARK_PITCH)
        for r in range(rows) for lane in lanes for side in (-1, 1)
    ]
    if count > len(spots):
        raise LayoutError(f"the apron has parking for {len(spots)} carts, not {count}")
    return spots[:count]


def _add_cart_fixtures(fac: Facility) -> None:
    """What a cart-picking run adds to a building with a pick module (the cart building): a
    parking spot for each cart. The stations, the belt and the sort lanes are the building's own
    (`_add_amr_front`)."""
    roster = config.active().policy.roster
    if AMR_MODULE is None:
        raise LayoutError("cart pickers need a pick module: run a site profile that declares amrModule")
    if roster.robots > 0:
        raise LayoutError("a pick module is worked by robots or by cart pickers, not both: set one roster to 0")
    for i, (x, z) in enumerate(cart_park_points(roster.cart_pickers)):
        fac.add(Location(cart_park_id(i), "CART_PARK", "PR", (x, 0.0, z)))
    if config.active().policy.cart.carts_per_bay == 2:
        _add_cart_stands(fac)


#: Where a bay's second cart stands: on the face line, 1.5 m behind the bay's own point on the
#: pick loop, so 0.3 m separates the two carts and the second reaches 0.4 m past the bay's end.
#: The cart at the bay is reached past the second stand, never the other way round. The traffic
#: planner sweeps a cart's way across the aisle up to 0.8 m from its spur; at 1.3 m that sweep
#: caught the cart standing behind, and on book 42 with 26 carts 567 cart moves found no planned
#: route, against 15 at 1.5 m and 4 with one cart a bay.
CART_STAND_BEHIND = 1.5


def cart_stand_id(bay: str) -> str:
    """A bay's second cart stand. Not a slot: ``-C2`` is no ``-S<n>``, so it is a point of its own."""
    return f"{bay}-C2"


def _add_cart_stands(fac: Facility) -> None:
    """A second stand at every bay of the pick module, behind the bay's own point on the pick
    loop (`flows/amr.py::pick_sequence`): up the even walkways, down the odd ones."""
    walkways = amr_pick_walkways()
    bays: dict[str, Location] = {}
    for loc in fac.locations.values():
        if loc.type == "EACH_PICK" and in_amr_module(loc.aisle):
            bays.setdefault(amr_bay(loc.id), loc)
    for bay, loc in sorted(bays.items()):
        side = "E" if loc.pos[0] > rack_block_x(loc.aisle) else "W"
        k = walkways.index(loc.aisle if side == "W" else loc.aisle + 1)
        behind = -1.0 if k % 2 == 0 else 1.0
        fac.add(Location(
            cart_stand_id(bay), "CART_STAND", loc.zone,
            (loc.pos[0], 0.0, loc.pos[2] + behind * CART_STAND_BEHIND), aisle=loc.aisle,
        ))


def _add_amr_front(fac: Facility) -> None:
    """The robot module's front end: its stations and their queues, and the dock
    sorter's lanes, each with its palletizer's stand and its pallet spots.

    Part of the building rather than of a robot deployment: a module's cartons leave it on the
    belt whoever picked them.
    """
    queues = amr_queue_points()
    for i, ((rx, rz), (sx, sz)) in enumerate(amr_station_points()):
        station = amr_station_id(i)
        fac.add(Location(station, "AMR_STATION", "PR", (rx, 0.0, rz)))
        fac.add(Location(amr_station_stand_id(station), "AMR_STATION_STAND", "PR", (sx, 0.0, sz)))
        for q, (qx, qz) in enumerate(queues[i]):
            fac.add(Location(amr_queue_id(station, q), "AMR_QUEUE", "PR", (qx, 0.0, qz)))
    _add_sort_lanes(fac)


def _add_sort_lanes(fac: Facility) -> None:
    for k, lane in enumerate(amr_sort_lanes()):
        sx, sz = lane["stand"]
        fac.add(Location(amr_sort_stand_id(k), "SORT_STAND", "PK", (sx, 0.0, sz)))
        for j, (px, pz) in enumerate(lane["pallets"]):
            fac.add(Location(amr_sort_pallet_id(k, j), "SORT_PALLET", "PK", (px, 0.0, pz)))


def _add_asrs(fac: Facility) -> None:
    """The shuttle module's locations.

    The system is one location to the building: which tote stands in which position is the
    system's own data, as it is on a site, where the warehouse system books stock into the
    module and the module's controller keeps the rest. Each goods-to-person station and each
    decant station is a location, where its operator stands, and a decant station has the
    spot its pallet is set down on, which is where the truck that brings it stops. The sort
    and build area in front is the one a robot module has.
    """
    plan = ASRS_MODULE["plan"]
    sx0, sx1, rz0, _ = plan["structure"]
    fac.add(Location(ASRS_STORAGE_ID, "ASRS_STORAGE", "AS", ((sx0 + sx1) / 2, 0.0, rz0)))
    for j in range(len(plan["station_xs"])):
        x, z = asrs_plan.station_points(plan, j)["stand"]
        fac.add(Location(gtp_station_id(j), "GTP_STATION", "AS", (x, 0.0, z)))
    for j in range(len(plan["decant_zs"])):
        p = asrs_plan.decant_points(plan, j)
        fac.add(Location(decant_station_id(j), "DECANT_STATION", "AS", (p["stand"][0], 0.0, p["stand"][1])))
        fac.add(Location(decant_pallet_id(j), "DECANT_PALLET", "AS", (p["truck"][0], 0.0, p["truck"][1])))
    _add_sort_lanes(fac)


#: Where an associate stands to pick into a robot at a bay. The robot parks on the
#: bay's own point, so the person cannot stand there too: they stand a robot's length along
#: the aisle and closer to the shelving, where they reach the slots and turn to the robot,
#: and where a robot passing in the near lane still clears them.
AMR_PICK_STAND_ALONG = 1.25
AMR_PICK_STAND_FROM_RACK = 0.5


def amr_bay(loc_id: str) -> str:
    """The bay a shelf slot is in, which is where a robot stops to have it picked. Any other
    point is its own: ``AMR-STATION-1`` is a station, not slot ``TATION-1`` of a bay ``AMR``."""
    head, sep, tail = loc_id.rpartition("-S")
    return head if sep and tail.isdigit() else loc_id


def amr_pick_stand_id(bay: str) -> str:
    return f"{bay}-ZP"


def amr_station_id(index: int) -> str:
    return f"AMR-STATION-{index + 1}"


def amr_sort_stand_id(lane: int) -> str:
    return f"SORT-STAND-{lane + 1:02d}"


def amr_queue_id(station: str, place: int) -> str:
    return f"{station}-Q{place + 1}"


def amr_sort_pallet_id(lane: int, side: int) -> str:
    return f"SORT-PALLET-{lane + 1:02d}{'AB'[side]}"


def amr_station_stand_id(point: str) -> str:
    return f"{point}-OP"


# -- the robot module's front end ---------------------------------------------

#: The module's front end. Drop-off and induct stations stand along the front of its apron,
#: each with its associate; a takeaway belt runs in front of them at waist height, climbs over
#: the main aisle and turns west into the old pack bay, where it comes down and runs on as the
#: sorter of the sort and build area, which stands in front of the module and no further. Its
#: lanes run toward the front corridor, a lane for each destination loading at once (fewer than
#: the doors: never are all of them loading) and an overflow and a hospital lane at its tail,
#: each gravity roller ending at a palletizer with a pallet either side; a shipper takes each
#: built pallet from the front corridor to its door's staging, as from the pack line it
#: replaces. The belt
#: is the robot area's front edge: robots and the people working with them never cross the main
#: aisle, and trucks reach the module by its outer aisles and from the north. Heights are the
#: belt's top surface, metres.
AMR_BELT_W = 0.8
AMR_BELT_TOP = 0.9
AMR_BELT_OVER = 3.0
#: Run from the foot of the incline to the turn over the main aisle, the turn's level landing
#: included.
AMR_BELT_CLIMB = 6.0
#: Below this a belt section blocks a lift truck; above it floor traffic passes underneath.
AMR_BELT_CLEAR = 2.6
#: A lift truck's reach either side of a lane's centreline: its keep-right offset and half
#: its width. A pallet spot between two lanes needs its own width plus this on both sides.
AMR_LANE_CLEAR = 1.45
#: The sorter's descent from its turn over the main aisle, the turn's level landing included,
#: and how far it runs on past its last lane.
AMR_SORT_DESCENT = 5.6
AMR_SORT_TAIL = 1.0
AMR_SORT_PALLET = (1.2, 1.0)
#: A sort lane is gravity roller this wide, falling this far over its run so cartons roll
#: down it and queue at its end. Its pallets stand this far either side of the lane's line,
#: set back this far from the front corridor's lanes so a jack comes in square; the lanes
#: stand this far apart, which leaves a metre between neighbouring pallets.
AMR_SORT_LANE_W = 0.6
AMR_SORT_LANE_DROP = 0.15
AMR_SORT_PALLET_DX = 1.0
AMR_SORT_PALLET_SETBACK = 0.5
AMR_SORT_LANE_PITCH = 4.2
#: A palletizer stands this far from the end of their lane and from the near edge of their
#: pallets: a step and a turn between them.
AMR_SORT_REACH = 0.5
#: Depths into the apron from the storage front: the belt, the associate's stand, the robot's
#: point at a station, the queue behind each station, the first and last rows of the charger
#: banks, and the apron's corridor along the rack ends.
AMR_APRON_DZ = {
    "belt": 0.4, "stand": 1.3, "robot": 2.4, "queue": (3.6, 4.8, 6.0),
    "bank": (4.0, 10.0), "corridor": 11.5,
}
#: The chargers stand in two banks at the ends of the apron, out of the stations' traffic and
#: set back from the belt so each end of it stays a clear walk in. A bank is an access lane
#: this far in from the apron's edge with a charger either side of it, this far off the lane,
#: in rows this far apart: a robot parks side on, nose to the lane.
AMR_BANK_INSET = 1.85
AMR_HOME_DX = 1.05
AMR_HOME_PITCH = 1.0


def amr_station_xs() -> list[float]:
    """Each station's x: the block centres nearest the module's middle, so the stations stand
    between aisle mouths and every pick aisle is a short drive from one. A shuttle module's
    stand where its plan puts them, in front of its aisles."""
    if AMR_MODULE is None:
        return list(ASRS_MODULE["plan"]["station_xs"])
    lo, hi = AMR_MODULE["blocks"]
    mid = (rack_block_x(lo) + rack_block_x(hi)) / 2
    count = AMR_MODULE["stations"]
    blocks = sorted(range(lo, hi + 1), key=lambda b: (abs(rack_block_x(b) - mid), b))
    if not 1 <= count <= len(blocks):
        raise LayoutError(f"a module of {hi - lo + 1} blocks has room for 1 to {len(blocks)} stations, not {count}")
    return sorted(rack_block_x(b) for b in blocks[:count])


def amr_station_points() -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Each station's robot point and its associate's stand. The robot pulls in facing the
    belt; the associate between them takes a carton off the robot, closes it and turns to set
    it on the belt, then turns back to load the robot's next cartons."""
    z0 = STORAGE["z"][0]
    return [((x, z0 + AMR_APRON_DZ["robot"]), (x, z0 + AMR_APRON_DZ["stand"])) for x in amr_station_xs()]


def amr_station_tables() -> list[tuple[float, float, float, float]]:
    """Each station's table of cartons built ahead, x0, x1, z0, z1, beside its associate."""
    if AMR_MODULE is None:
        return []
    z = STORAGE["z"][0] + AMR_APRON_DZ["stand"]
    return [(x + 0.9, x + 1.9, z - 0.3, z + 0.3) for x in amr_station_xs()]


def amr_apron_corridor_z() -> float:
    return STORAGE["z"][0] + AMR_APRON_DZ["corridor"]


def amr_crossing_x() -> float:
    """Where the belt turns to cross the main aisle: an incline's run east of the last station.
    A shuttle module's stations stand along its whole front, so its belt crosses as far east
    as the module's outer aisle allows."""
    if AMR_MODULE is None:
        return amr_extent()[1] - ASRS_CROSSING_INSET
    x = amr_station_xs()[-1] + 1.0 + AMR_BELT_CLIMB
    nxt = min(a for a in travel_aisle_xs() if a > x)
    if x + AMR_BELT_W / 2 > nxt - AMR_LANE_CLEAR:
        raise LayoutError(f"the belt crosses the main aisle at x {x:.2f}, too close to the aisle at {nxt:.2f}")
    return x


def amr_sort_z() -> float:
    """The sorter's centreline: along the back of the old pack bay, a belt's width clear of the
    main aisle's lanes."""
    return MID_CORRIDOR_Z - AMR_LANE_CLEAR - AMR_BELT_W


def amr_sort_lanes() -> list[dict]:
    """The sort and build area's lanes, east to west from the foot of the belt's descent: one
    for each destination loading at once, then the overflow and hospital lanes at the sorter's
    tail. Each runs from the sorter's edge down toward the front corridor, to the palletizer who
    stands at its end and builds on the pallets either side. The area stands in front of the
    robot module and no further: it must leave the module's outer aisles, and every aisle
    beyond them, their straight run down to the dock."""
    module = front_module()
    if module is None:
        return []
    top = amr_sort_z() - AMR_BELT_W / 2
    pz = FRONT_CORRIDOR_Z + AMR_LANE_CLEAR + AMR_SORT_PALLET_SETBACK + AMR_SORT_PALLET[1] / 2
    stand = pz + AMR_SORT_PALLET[1] / 2 + AMR_SORT_REACH
    end = stand + AMR_SORT_REACH
    if top - end < 4.0:
        raise LayoutError(f"the sort lanes would be {top - end:.1f} m long; they need 4 m to queue cartons")
    first = amr_crossing_x() - AMR_SORT_DESCENT - AMR_BELT_W - AMR_SORT_LANE_W / 2
    kinds = ["destination"] * module["sort_lanes"] + ["overflow", "hospital"]
    lanes = []
    for k, kind in enumerate(kinds):
        x = round(first - k * AMR_SORT_LANE_PITCH, 3)
        lanes.append({
            "x": x, "kind": kind, "door": None, "top": top, "end": end, "stand": (x, stand),
            "pallets": [(round(x + side * AMR_SORT_PALLET_DX, 3), pz) for side in (-1, 1)],
        })
    west = lanes[-1]["pallets"][0][0] - AMR_SORT_PALLET[0] / 2
    if west - AMR_LANE_CLEAR - FURNITURE_CLEARANCE <= amr_extent()[0]:
        raise LayoutError(
            f"{len(kinds)} sort lanes reach x {west:.1f}, past the front of the robot module: "
            f"it has room for fewer"
        )
    return lanes


def amr_sort_band_xs() -> tuple[float, float] | None:
    """The x span of the sort and build area, from a truck's reach and the furniture clearance
    west of its last pallets to the belt's crossing. No front-of-house vertical runs through it:
    like the pack bay it replaces, it is entered from the front corridor by the spurs to its
    pallets and stands."""
    if front_module() is None:
        return None
    west = amr_sort_lanes()[-1]["pallets"][0][0] - AMR_SORT_PALLET[0] / 2
    return (west - AMR_LANE_CLEAR - FURNITURE_CLEARANCE, amr_crossing_x() + AMR_BELT_W)


def amr_belt_path() -> list[tuple[float, float, float]]:
    """The belt's centreline, (x, z, top height), from its head west of the first station to
    the sorter's tail past its last lane: along the stations, up and over the main aisle, then
    west and down into the old pack bay. Every run lies along x or along z, and the belt turns
    only where it runs level."""
    xs = amr_station_xs()
    zb = STORAGE["z"][0] + AMR_APRON_DZ["belt"]
    head = max(a for a in travel_aisle_xs() if a < xs[0]) - 1.25
    climb, cross, zs = xs[-1] + 1.0, amr_crossing_x(), amr_sort_z()
    if AMR_MODULE is None:
        # A shuttle module: the belt starts beside the first station and runs level to the
        # foot of the same incline.
        head, climb = xs[0] - ASRS_BELT_HEAD, cross - AMR_BELT_CLIMB
    down = cross - AMR_SORT_DESCENT
    lanes = amr_sort_lanes()
    if lanes[0]["x"] + AMR_SORT_LANE_W / 2 > down - AMR_BELT_W:
        raise LayoutError(f"the sorter's first lane at x {lanes[0]['x']:.1f} would leave it on its descent")
    tail = lanes[-1]["x"] - AMR_SORT_TAIL
    return _level_turns([
        (head, zb, AMR_BELT_TOP), (climb, zb, AMR_BELT_TOP), (cross, zb, AMR_BELT_OVER),
        (cross, zs, AMR_BELT_OVER), (down, zs, AMR_BELT_TOP), (tail, zs, AMR_BELT_TOP),
    ])


def _level_turns(path: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """`path` with a level landing beside each of its turns. A belt cannot turn on a slope: it
    turns on a flat square a belt's width across, so a slope that meets a turn stops half a
    width short of it, at the turn's height."""
    half = AMR_BELT_W / 2

    def axis(a, b) -> int:
        if (a[0] != b[0]) == (a[1] != b[1]):
            raise LayoutError(f"the belt's run from {a[:2]} to {b[:2]} does not lie along x or along z")
        return 0 if a[0] != b[0] else 1

    def short_of(a, b, d):
        """The point `d` along the run from `a` towards `b`, at `a`'s height."""
        t = d / (abs(b[0] - a[0]) + abs(b[1] - a[1]))
        return (round(a[0] + (b[0] - a[0]) * t, 3), round(a[1] + (b[1] - a[1]) * t, 3), a[2])

    turns = {i for i in range(1, len(path) - 1) if axis(path[i - 1], path[i]) != axis(path[i], path[i + 1])}
    out = [path[0]]
    for i, (a, b) in enumerate(zip(path, path[1:])):
        sloped = a[2] != b[2]
        start, end = sloped and i in turns, sloped and i + 1 in turns
        if abs(b[0] - a[0]) + abs(b[1] - a[1]) <= half * (start + end):
            raise LayoutError(f"the belt's slope from {a[:2]} to {b[:2]} has no room to level off for its turn")
        if start:
            out.append(short_of(a, b, half))
        if end:
            out.append(short_of(b, a, half))
        out.append(b)
    return out


def amr_belt_footprints() -> list["Footprint"]:
    """The belt as floor footprints: solid where a truck could not pass under it, and laid
    end to end without overlapping, each corner belonging to the run that leaves it."""
    if front_module() is None:
        return []
    path, half = amr_belt_path(), AMR_BELT_W / 2
    out: list[Footprint] = []
    last = len(path) - 2
    for k, ((x0, z0, h0), (x1, z1, h1)) in enumerate(zip(path, path[1:])):
        length = abs(x1 - x0) + abs(z1 - z0)
        ux, uz = (x1 - x0) / length, (z1 - z0) / length
        s0, s1 = (-half if k > 0 else 0.0), (length - half if k < last else length)
        if (h0 < AMR_BELT_CLEAR) == (h1 < AMR_BELT_CLEAR):
            pieces = [(s0, s1, min(h0, h1) < AMR_BELT_CLEAR)]
        else:
            t = (AMR_BELT_CLEAR - h0) / (h1 - h0) * length
            pieces = [(s0, t, h0 < AMR_BELT_CLEAR), (t, s1, h1 < AMR_BELT_CLEAR)]
        for j, (a, b, solid) in enumerate(pieces):
            xa, xb = sorted((x0 + ux * a, x0 + ux * b))
            za, zb = sorted((z0 + uz * a, z0 + uz * b))
            if ux == 0:
                xa, xb = x0 - half, x0 + half
            else:
                za, zb = z0 - half, z0 + half
            out.append(Footprint(f"amr-belt-{k + 1}{'ab'[j]}", xa, xb, za, zb, solid=solid))
    return out


def amr_front_closed_aisles() -> set[float]:
    """Travel aisles whose mouth onto the main aisle the belt closes: they begin at the
    apron's corridor instead."""
    if front_module() is None:
        return set()
    z0 = STORAGE["z"][0]
    closed = set()
    for box in amr_belt_footprints():
        if box.solid and box.z0 >= z0 - 0.5 and box.z1 <= z0 + 1.0:
            closed.update(x for x in travel_aisle_xs() if box.x0 <= x <= box.x1)
    return closed


def amr_home_id(index: int) -> str:
    return f"CHG-R-{index + 1:02d}"


def amr_charger_lanes() -> list[float]:
    """The x of each charger bank's access lane: one bank at each end of the apron."""
    lo, hi = AMR_MODULE["blocks"]
    half = STORAGE["bay_depth"]
    return [rack_block_x(lo) - half + AMR_BANK_INSET, rack_block_x(hi) + half - AMR_BANK_INSET]


def amr_home_points(count: int) -> list[tuple[float, float]]:
    """A charger per robot, where an idle robot waits and charges: in the two banks at the ends
    of the apron, a charger either side of each bank's access lane, nearest the stations
    first.

    A fleet larger than the two banks hold takes chargers either side of each station's way out
    through the apron as well, where a cart building parks its carts (`cart_park_points`): in
    the banks' rows, from the row nearest the apron's corridor down, so the first of them stand
    clear of the stations' row. A column that would stand against an end bank's is left out.
    """
    z0 = STORAGE["z"][0]
    first, last = AMR_APRON_DZ["bank"]
    rows = int(round((last - first) / AMR_HOME_PITCH)) + 1
    spots = [
        (lane + side * AMR_HOME_DX, z0 + first + r * AMR_HOME_PITCH)
        for r in range(rows) for lane in amr_charger_lanes() for side in (-1, 1)
    ]
    if count > len(spots):
        banked = {x for x, _ in spots}
        columns = [
            lane + side * AMR_HOME_DX
            for lane in sorted({amr_station_exit_x(x) for x in amr_station_xs()}) for side in (-1, 1)
        ]
        columns = [x for x in columns if all(abs(x - b) >= 2 * AMR_HOME_DX for b in banked)]
        spots += [(x, z0 + last - r * AMR_HOME_PITCH) for r in range(rows) for x in columns]
    if count > len(spots):
        raise LayoutError(f"the apron's chargers hold {len(spots)} robots, not {count}")
    return spots[:count]


def amr_queue_points() -> list[list[tuple[float, float]]]:
    """Each station's queue, nearest first: the spots behind its robot point where the robots
    due at it next wait their turn, in the lane they come down from the apron's corridor."""
    z0 = STORAGE["z"][0]
    return [[(x, z0 + dz) for dz in AMR_APRON_DZ["queue"]] for x in amr_station_xs()]


def amr_station_exit_x(x: float) -> float:
    """Where a robot leaving the station at ``x`` turns north: the next aisle east, which runs
    on down through the apron to the stations' row."""
    return min(a for a in travel_aisle_xs() if a > x)


def _amr_side_face(loc: Location) -> tuple[str, int]:
    """The side of its rack block a module bay, or the stand in front of it, is on, and its face."""
    side = "E" if loc.pos[0] > rack_block_x(loc.aisle) else "W"
    face = next(f for f in range(FACES_PER_SIDE) if abs(face_z(f) - loc.pos[2]) < 0.01 or abs(face_z(f) + AMR_PICK_STAND_ALONG - loc.pos[2]) < 0.01)
    return side, face


def amr_zone_of(loc: Location) -> int:
    """The associate zone a module bay belongs to: its pick aisle, then its section.

    Zones are numbered aisle by aisle from the module's west end, sections front to back, so
    zone ``k`` is pick aisle ``k // sections``, section ``k % sections``.
    """
    side, face = _amr_side_face(loc)
    walkway = loc.aisle if side == "W" else loc.aisle + 1
    aisle_index = amr_pick_walkways().index(walkway)
    section = next(i for i, faces in enumerate(amr_sections()[0]) if face in faces)
    return aisle_index * AMR_MODULE["sections"] + section


def amr_bay_place(loc: Location) -> tuple[int, int]:
    """Where a module bay stands along its zone, and how many bays the zone has.

    Counted from the zone's front, the two bays facing each other across the walkway one after
    the other, the one on the east side of its rack block first, as the pick loop takes them
    (`flows/amr.py::pick_sequence`). A zone worked in cells is cut into runs of this count
    (`shifts.cell_of`): a cell is a part of a zone, never a section of its own, and the building
    has no more cross-aisles for it.
    """
    side, face = _amr_side_face(loc)
    faces = next(faces for faces in amr_sections()[0] if face in faces)
    return 2 * faces.index(face) + (0 if side == "E" else 1), 2 * len(faces)


def amr_zone_count() -> int:
    return len(amr_pick_walkways()) * AMR_MODULE["sections"] if AMR_MODULE else 0


def _add_pack(fac: Facility) -> None:
    for i, x in enumerate(PACK["xs"]):
        fac.add(Location(f"PK-{i + 1}", "PACK", "PK", (x, 0.0, PACK["z"])))
        for row in range(PACK_QUEUE_ROWS):
            for col in range(PACK_QUEUE_COLS):
                index = row * PACK_QUEUE_COLS + col
                offset_x = (col - (PACK_QUEUE_COLS - 1) / 2) * PACK_QUEUE_PITCH_X
                fac.add(
                    Location(
                        f"PK-{i + 1}-Q{index + 1:02d}",
                        "PACK",
                        "PK",
                        (
                            x + offset_x,
                            0.0,
                            PACK["z"]
                            + PACK_BENCH_SIZE[2] / 2
                            + PACK_QUEUE_GAP
                            + row * PACK_QUEUE_PITCH_Z,
                        ),
                    )
                )


def _add_pack_build(fac: Facility) -> None:
    """The pallet stand beside each pack station.

    Finished cartons are stacked here onto a pallet, and a pallet jack takes it to
    staging when it is full. This replaces a sorter loop and its twelve discharge lanes:
    the building is a hand-worked DC now, not an automated one, and every carton's whole
    journey is on a pallet or on a machine rather than riding a belt.
    """
    for i, x in enumerate(PACK["xs"]):
        # In *front* of the bench, not beside it. Alongside put the stand half a metre off
        # the bench's east edge, so a shipper coming from the west drove through the bench
        # to reach it — 193 paths did. In front, the front corridor serves it directly.
        fac.add(Location(f"PB-{i + 1}", "PACK_BUILD", "PK", (x + 3.0, 0.0, PACK["z"] - 2.6)))


#: Where a jack waits after dropping in a staging lane. A real dock has a service line
#: in front of the lanes; without one, idle shippers and case pickers stood in the lanes
#: themselves, inside each other and inside the freight — the largest collision cluster
#: in the building.
STAGE_STAND_DZ = 2.4
STAGE_STAND_EVERY = 6


#: Where the service stands sit: between the outbound doors, south of
#: the dock corridor's lanes. Spaced along the lane grid at z 4.5 they were a metre off the
#: corridor's eastbound lane, and three of the seven sat on a door's own vertical — a jack
#: waiting there stood in the lane every loader used to reach that door. Midway between two
#: doors a parked jack is 3.4 m clear of both door lanes, and nose-in from the corridor at
#: this depth it clears the eastbound lane by 0.2 m. One per gap between doors: seven, the
#: jack roster the line has always had to cover. (STAGE_STAND_DZ and _EVERY above no longer
#: place anything; they stay because the app's layout fingerprint still mirrors them.)
STAGE_STAND_Z = 3.2


def _add_stage_stands(fac: Facility) -> None:
    for i in range(DOCK_OUT["count"] - 1):
        x = (dock_out_x(i) + dock_out_x(i + 1)) / 2
        fac.add(Location(f"SS-STAND-{i + 1:02d}", "STAGE_STAND", "SS", (x, 0.0, STAGE_STAND_Z)))


def _add_stage(fac: Facility) -> None:
    x0, x1 = STAGE["x"]
    z0, z1 = STAGE["z"]
    cols, rows = STAGE["cols"], STAGE["rows"]
    for c in range(cols):
        for r in range(rows):
            x = x0 + (x1 - x0) * (c + 0.5) / cols
            z = z0 + (z1 - z0) * (r + 0.5) / rows
            for level in range(STAGE_LEVELS):
                fac.add(
                    Location(
                        f"ST-{c + 1:02d}{r + 1:02d}-L{level}",
                        "STAGE",
                        "SS",
                        (x, level * STAGE_LEVEL_HEIGHT, z),
                        level=level,
                    )
                )


def _add_storage(fac: Facility) -> None:
    level_h = STORAGE["level_height"]
    for aisle in range(STORAGE["aisle_count"]):
        cx = rack_block_x(aisle)
        for side, sign in (("W", -1.0), ("E", 1.0)):
            fx = cx + sign * FACE_OFFSET
            faces = faces_in_block(aisle)
            if in_asrs_module(aisle):
                # The shuttle module stands here: no racking, and no location but its own.
                continue
            if in_amr_module(aisle):
                _add_amr_side(fac, aisle, side, fx)
                continue
            if aisle in RESERVE_AISLES:
                # Pallet reserve on the floor and every beam level, and no pick face.
                for f in range(faces):
                    for level in (0, *STORAGE["reserve_levels"]):
                        fac.add(Location(
                            face_id(aisle, side, f, level), "RACK_RESERVE", "PR",
                            (fx, level * level_h, face_z(f)), level=level, aisle=aisle,
                        ))
                continue
            if is_bulk_aisle(aisle):
                # Floor-stacked bulk: no racking, one block per bay position.
                for b in range(faces):
                    fac.add(
                        Location(
                            bulk_id(aisle, side, b),
                            "BULK_RESERVE",
                            "PR",
                            (fx, 0.0, face_z(b)),
                            level=0,
                            stack_max=3,
                            aisle=aisle,
                        )
                    )
                continue

            face_type = "EACH_PICK" if aisle in EACH_PICK_AISLES else "CASE_PICK"
            for f in range(faces):
                z = face_z(f)
                fac.add(
                    Location(face_id(aisle, side, f, 0), face_type, "PR", (fx, 0.0, z), level=0, aisle=aisle)
                )
                for level in STORAGE["reserve_levels"]:
                    fac.add(
                        Location(
                            face_id(aisle, side, f, level),
                            "RACK_RESERVE",
                            "PR",
                            (fx, level * level_h, z),
                            level=level,
                            aisle=aisle,
                        )
                    )


def _add_amr_side(fac: Facility, aisle: int, side: str, fx: float) -> None:
    """One side of a module block: shelf slots facing a pick aisle, or pallet reserve facing
    a reserve aisle. Nothing stands in the apron row or the cross-aisle rows."""
    level_h = STORAGE["level_height"]
    m = AMR_MODULE
    for faces in amr_sections()[0]:
        for f in faces:
            z = face_z(f)
            if amr_pick_side(aisle, side):
                for shelf in range(m["levels"]):
                    for slot in range(m["slots"]):
                        fac.add(Location(
                            amr_slot_id(aisle, side, f, shelf, slot), "EACH_PICK", "PR",
                            (fx, AMR_SHELF_Y[shelf], z), level=0, aisle=aisle,
                        ))
            else:
                for level in (0, *STORAGE["reserve_levels"]):
                    fac.add(Location(
                        face_id(aisle, side, f, level), "RACK_RESERVE", "PR",
                        (fx, level * level_h, z), level=level, aisle=aisle,
                    ))


#: Where a trailer sets up before backing onto a door: off to one side and clear of the
#: wall, so the reverse is a curve rather than a straight shove.
#: Sideways offset, kept *inside* the 8 m door pitch. Widening it past one door made the
#: backing arc sweep across two neighbours, so a rig reversed through whatever was parked
#: between — worse, not better. A real driver sets up a little to one side and backs in
#: nearly square; the swing has to stay within a door of its target so the neighbour
#: interlock actually covers it.
DOCK_APPROACH_DX = 6.0
#: And far enough out that the manoeuvring lane clears the tails of rigs already parked —
#: a 16.5 m rig on a door reaches z = -16.9, so a lane at -18 was cutting through them.
DOCK_APPROACH_Z = -20.0


def approach_id(door_id: str, side: str) -> str:
    """Set-up point on one side of a door. ``side`` is 'E' or 'W'."""
    return f"AP-{door_id}-{side}"


def _add_dock_approaches(fac: Facility) -> None:
    """A set-up point either side of every door.

    A driver passes the door and then reverses back onto it, so which side they set up on
    depends on which way they came. With only one set-up point, half the trailers had to
    drive past the door and double back before they could even start the manoeuvre.
    """
    for door in [loc for loc in list(fac.locations.values()) if loc.type in ("DOCK_IN", "DOCK_OUT")]:
        for side, sign in (("E", 1.0), ("W", -1.0)):
            fac.add(
                Location(
                    approach_id(door.id, side),
                    # Typed as a yard position because that is what it is; callers that
                    # mean the parking bays filter on the "Y-" prefix.
                    "YARD_SLOT",
                    "YD",
                    (door.pos[0] + sign * DOCK_APPROACH_DX, 0.0, DOCK_APPROACH_Z),
                )
            )


def dock_bays() -> list[tuple[float, float]]:
    return [(CHARGE_DOCK["x0"] + i * CHARGE_DOCK["step"], CHARGE_DOCK["z"]) for i in range(CHARGE_DOCK["count"])]


def _add_charge_bays(fac: Facility) -> None:
    for bays, prefix in ((north_bays(), "CHG-N"), (dock_bays(), "CHG-D")):
        for i, (x, z) in enumerate(bays):
            fac.add(
                Location(
                    f"{prefix}-{i + 1:02d}",
                    "CHARGE",
                    "PR" if prefix == "CHG-N" else "SS",
                    (x, 0.0, z),
                )
            )


def bay_approach_id(slot_id: str, side: str) -> str:
    return f"AP-{slot_id}-{side}"


def road_id(door_id: str, side: str) -> str:
    """Where a departing rig joins the yard road, already turned toward the gate."""
    return f"RD-{door_id}-{side}"


def _add_yard(fac: Facility) -> None:
    for i, x in yard_bay_xs():
        fac.add(Location(f"Y-{i + 1:02d}", "YARD_SLOT", "YD", (x, 0.0, YARD["slot_z"])))
        # A set-up point either side of the bay, on the road. A rig pulls past its bay and
        # reverses in, so it comes to rest nose-out and can pull straight forward when it
        # is called to a door. Driving in nose-first left it facing the dead end, and the
        # only way out was a 177-degree spin on the spot at zero speed — the single most
        # unphysical thing in the whole animation.
        for side, sign in (("E", 1.0), ("W", -1.0)):
            fac.add(
                Location(
                    bay_approach_id(f"Y-{i + 1:02d}", side),
                    "YARD_SLOT",
                    "YD",
                    (x + sign * BAY_APPROACH_DX, 0.0, YARD_ROAD_Z),
                )
            )
    for door in [loc for loc in list(fac.locations.values()) if loc.type in ("DOCK_IN", "DOCK_OUT")]:
        for side, sign in (("E", 1.0), ("W", -1.0)):
            fac.add(
                Location(
                    road_id(door.id, side),
                    "YARD_SLOT",
                    "YD",
                    (door.pos[0] + sign * ROAD_TURN_DX, 0.0, YARD_ROAD_Z),
                )
            )
    gx, gz = YARD["gate"]
    fac.add(Location("GATE", "GATE", "YD", (gx, 0.0, gz)))


# --------------------------------------------------------------------------------------
# Navigation graph
# --------------------------------------------------------------------------------------


#: Clearance a corridor keeps from the furniture it stops short of.
FURNITURE_CLEARANCE = 0.4


def _clipped_top(x: float, lo: float, hi: float) -> float:
    """How far north a vertical at ``x`` may run before it would enter furniture.

    The graph is *derived* from the floor plan rather than checked against it. Before
    this, which verticals crossed the pack benches was worked out by hand and recorded in
    a docstring — and got it wrong: the reasoning considered the 10 m grid and forgot that
    travel-aisle and dock-door verticals are on the same grid, so six lanes ran straight
    through the benches for as long as that comment claimed none did.
    """
    top = hi
    for box in fixed_footprints():
        if not box.solid or not (box.x0 <= x <= box.x1):
            continue
        if box.z1 <= lo or box.z0 >= top:
            continue
        top = min(top, box.z0 - FURNITURE_CLEARANCE)
    return max(top, lo)


def _grid_xs() -> list[float]:
    """Front-of-house vertical corridors: a 10 m grid plus every door and travel aisle.

    Where each one may *run* is not decided here — ``_clipped_top`` stops it short of any
    furniture it would otherwise enter. This list is only the set of x positions worth
    having a lane at.
    """
    xs = {float(x) for x in range(10, int(BUILDING_SIZE[0]), 10)}
    xs.update(dock_in_x(i) for i in range(DOCK_IN["count"]))
    xs.update(dock_out_x(i) for i in range(DOCK_OUT["count"]))
    xs.update(travel_aisle_xs())
    return sorted(xs)


def _build_graph(fac: Facility) -> None:
    g = fac.graph
    x_lo, x_hi = 4.0, BUILDING_SIZE[0] - 4.0

    # East-west corridors. The north one follows the back wall round any notch.
    for z in (DOCK_CORRIDOR_Z, FRONT_CORRIDOR_Z, MID_CORRIDOR_Z):
        g.add_segment(Segment(axis="x", fixed=z, lo=x_lo, hi=x_hi))
    corridors = north_corridors()
    for lo, hi, z in corridors:
        g.add_segment(Segment(axis="x", fixed=z, lo=lo, hi=hi))
    g.add_segment(Segment(axis="x", fixed=STAGE_CORRIDOR_Z, lo=STAGE["x"][0] - 2.0, hi=x_hi))

    # Front-of-house verticals tie the dock, front and mid corridors together — except
    # across the pack bay, where a vertical is a lane through a workstation. Pack is
    # entered from the front corridor by its own spurs and passed by on the front (z=16)
    # or the mid (z=26) corridor, which is what "a dead end you pull into" has to mean in
    # the graph rather than in a comment. Six verticals crossed the benches before this:
    # the 10 m grid clears them, but the travel-aisle and dock-door verticals never did.
    sort_xs = amr_sort_band_xs()
    for x in _grid_xs():
        top = _clipped_top(x, FRONT_CORRIDOR_Z, MID_CORRIDOR_Z)
        # The robot module's sort and build area is entered from the front corridor
        # by the spurs to its pallets and stands, as the pack bay is: no vertical runs through.
        if sort_xs is not None and sort_xs[0] <= x <= sort_xs[1]:
            top = FRONT_CORRIDOR_Z
        g.add_segment(Segment(axis="z", fixed=x, lo=DOCK_CORRIDOR_Z, hi=top))

    # Travel aisles run north from the mid corridor to the north corridor, between the
    # back-to-back rack blocks.
    closed = amr_front_closed_aisles()
    exits = {amr_station_exit_x(x) for x in amr_station_xs()} if AMR_MODULE is not None else set()
    for x in travel_aisle_xs():
        if ASRS_MODULE is not None and ASRS_MODULE["plan"]["x0"] < x < ASRS_MODULE["plan"]["x1"]:
            # A shuttle module stands on these aisles: only its outer two remain.
            continue
        top = max(z for lo, hi, z in corridors if lo - 1e-6 <= x <= hi + 1e-6)
        bottom = amr_apron_corridor_z() if x in closed else MID_CORRIDOR_Z
        if x in exits:
            bottom = STORAGE["z"][0] + AMR_APRON_DZ["robot"]
        g.add_segment(Segment(axis="z", fixed=x, lo=bottom, hi=top))

    # A robot module's cross-aisles: through every block of the module, from its
    # first aisle to its last, so robots and people cross between aisles mid-run.
    if AMR_MODULE is not None:
        x0, x1, _, _ = amr_extent()
        for z in amr_cross_zs():
            g.add_segment(Segment(axis="x", fixed=z, lo=x0, hi=x1))
        # And across its apron along the rack ends: the robots' own way between aisles, now
        # that the belt closes the aisle mouths onto the main aisle.
        g.add_segment(Segment(axis="x", fixed=amr_apron_corridor_z(), lo=x0, hi=x1))
        # Each station's queue lane comes down from that corridor to the station, and its way
        # out runs east along the stations' row to the next aisle, which runs on down to meet
        # it: a robot comes in behind the one being served and leaves past no one.
        row = STORAGE["z"][0] + AMR_APRON_DZ["robot"]
        for x in amr_station_xs():
            g.add_segment(Segment(axis="z", fixed=x, lo=row, hi=amr_apron_corridor_z()))
            g.add_segment(Segment(axis="x", fixed=row, lo=x, hi=amr_station_exit_x(x)))
        # A charger bank's access lane runs down from the corridor between its two columns.
        for x in amr_charger_lanes():
            g.add_segment(Segment(
                axis="z", fixed=x, lo=STORAGE["z"][0] + AMR_APRON_DZ["bank"][0], hi=amr_apron_corridor_z(),
            ))

    # A shuttle module: the walk along the front of its stations, from the module's
    # west aisle, and a lane to each decant station's pallet spot from its east aisle. Nothing
    # else on its floor is somewhere a person or a truck goes.
    if ASRS_MODULE is not None:
        plan = ASRS_MODULE["plan"]
        g.add_segment(Segment(axis="x", fixed=plan["z"]["stand"], lo=plan["x0"], hi=plan["station_xs"][-1]))
        for z in plan["decant_zs"]:
            g.add_segment(Segment(axis="x", fixed=z, lo=plan["decant_x"]["truck"], hi=plan["x1"]))

    # Charge banks: an approach lane in front of each, and a spur per bay off it. The
    # north bank uses the north corridor as its lane.
    for x, z in north_bays():
        g.add_segment(Segment(axis="z", fixed=x, lo=z - CHARGE_SETBACK, hi=z))
    dock_lane_z = CHARGE_DOCK["z"] - CHARGE_LANE_GAP
    dock_xs = [CHARGE_DOCK["x0"] + i * CHARGE_DOCK["step"] for i in range(CHARGE_DOCK["count"])]
    g.add_segment(Segment(axis="x", fixed=dock_lane_z, lo=dock_xs[0] - 2.0, hi=dock_xs[-1] + 2.0))
    for x in dock_xs:
        g.add_segment(Segment(axis="z", fixed=x, lo=dock_lane_z, hi=CHARGE_DOCK["z"]))

    # Doors sit south of the dock corridor.
    for i in range(DOCK_IN["count"]):
        g.add_segment(Segment(axis="z", fixed=dock_in_x(i), lo=0.0, hi=DOCK_CORRIDOR_Z))
    for i in range(DOCK_OUT["count"]):
        g.add_segment(Segment(axis="z", fixed=dock_out_x(i), lo=0.0, hi=DOCK_CORRIDOR_Z))

    # The yard is its own network: gate -> road -> parking row, and road -> door approaches.
    g.add_segment(Segment(axis="x", fixed=YARD_ROAD_Z, lo=10.0, hi=x_hi))
    # A lane across the dock frontage, so a rig reaches its set-up point driving *parallel*
    # to the wall — which is the whole point of a set-up point. Reaching it head-on off the
    # road meant the backing arc had to swing through 180 degrees to get onto the door, and
    # it did so at the slowest part of the manoeuvre: 88 degrees inside half a metre.
    g.add_segment(Segment(axis="x", fixed=DOCK_APPROACH_Z, lo=4.0, hi=x_hi))
    # No through-route along the parking row itself. It had one, so trailers drove *down*
    # the row to reach a bay and came to rest pointing along it — a 16 m rig lying across
    # its neighbours 9.5 m away, which is where most of the yard collisions came from. A
    # bay is a dead end off the road.
    g.add_segment(Segment(axis="z", fixed=YARD["gate"][0], lo=YARD["gate"][1], hi=YARD_ROAD_Z))
    for _, x in yard_bay_xs():
        # Each bay hangs off the road, so a trailer turns in and parks nose-out.
        g.add_segment(Segment(axis="z", fixed=x, lo=YARD["slot_z"], hi=YARD_ROAD_Z))
    for i in range(DOCK_IN["count"]):
        g.add_segment(Segment(axis="z", fixed=dock_in_x(i), lo=YARD_ROAD_Z, hi=0.0))
    for i in range(DOCK_OUT["count"]):
        g.add_segment(Segment(axis="z", fixed=dock_out_x(i), lo=YARD_ROAD_Z, hi=0.0))

    g.finalize()
    g.indoors = lambda p: inside(p[0], p[1])

    # Attach every location to the network by a spur to the nearest corridor point.
    for loc in fac.locations.values():
        g.attach(loc.id, (loc.pos[0], loc.pos[2]))


# --------------------------------------------------------------------------------------
# Layout self-consistency
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Footprint:
    """A rectangle of floor that fixed furniture occupies, in metres."""

    id: str
    x0: float
    x1: float
    z0: float
    z1: float
    #: False for things that are destinations — a charge bay is meant to be driven into.
    #: True for things a travel corridor must never cross.
    solid: bool = True

    def overlaps(self, other: "Footprint", slack: float = 0.0) -> bool:
        return (
            self.x0 < other.x1 - slack
            and other.x0 < self.x1 - slack
            and self.z0 < other.z1 - slack
            and other.z0 < self.z1 - slack
        )


def fixed_footprints() -> list[Footprint]:
    """Every piece of immovable furniture on the floor.

    Placement used to be checked by reading the constants and thinking carefully, and that
    is exactly as reliable as it sounds: the dock charge bank's first bay was placed at
    (96, 21), which is inside pack bench 4, and a loader parked in the furniture for three
    and a half hours a day. Nothing complained, because nothing knew where the bench was.
    """
    boxes: list[Footprint] = []

    half_block = STORAGE["bay_depth"]
    for i in range(STORAGE["aisle_count"]):
        x = rack_block_x(i)
        if in_asrs_module(i):
            continue
        if in_amr_module(i):
            for k, (z0, z1) in enumerate(amr_runs()):
                boxes.append(Footprint(f"rack-block-{i}-{k}", x - half_block, x + half_block, z0, z1))
            continue
        boxes.append(
            Footprint(f"rack-block-{i}", x - half_block, x + half_block, STORAGE["z"][0], block_top(i))
        )

    if ASRS_MODULE is not None:
        boxes += [Footprint(*box) for box in asrs_plan.footprints(ASRS_MODULE["plan"])]

    for k, (tx0, tx1, tz0, tz1) in enumerate(amr_station_tables()):
        boxes.append(Footprint(f"amr-station-table-{k + 1}", tx0, tx1, tz0, tz1))
    boxes += amr_belt_footprints()
    w, d = AMR_SORT_PALLET
    for k, lane in enumerate(amr_sort_lanes()):
        x, half = lane["x"], AMR_SORT_LANE_W / 2
        boxes.append(Footprint(f"amr-sort-lane-{k + 1}", x - half, x + half, lane["end"], lane["top"]))
        for j, (px, pz) in enumerate(lane["pallets"]):
            boxes.append(Footprint(
                f"amr-sort-pallet-{k + 1}{'ab'[j]}", px - w / 2, px + w / 2, pz - d / 2, pz + d / 2, solid=False,
            ))

    bench_w, _, bench_d = PACK_BENCH_SIZE
    build_w, build_d = PACK_BUILD_SIZE
    for i, x in enumerate(PACK["xs"]):
        boxes.append(
            Footprint(
                f"pack-bench-{i + 1}",
                x - bench_w / 2,
                x + bench_w / 2,
                PACK["z"] - bench_d / 2,
                PACK["z"] + bench_d / 2,
            )
        )
        bx, bz = x + 3.0, PACK["z"] - 2.6
        boxes.append(
            Footprint(
                f"pack-build-{i + 1}",
                bx - build_w / 2,
                bx + build_w / 2,
                bz - build_d / 2,
                bz + build_d / 2,
                solid=False,
            )
        )

    # Floor-loaded grids are places freight is put down, so machines drive into them by
    # design; they are checked for overlap with other furniture but not for through-routes.
    boxes.append(Footprint("staging", *STAGE["x"], *STAGE["z"], solid=False))
    boxes.append(Footprint("receiving", *RECEIVING["x"], *RECEIVING["z"], solid=False))

    for bank, bays, name in ((CHARGE_NORTH, north_bays(), "chg-n"), (CHARGE_DOCK, dock_bays(), "chg-d")):
        for i, (x, z) in enumerate(bays):
            # A unit parks nose-in off its spur, long axis across the bank.
            boxes.append(
                Footprint(
                    f"{name}-{i + 1}",
                    x - bank["step"] / 2,
                    x + bank["step"] / 2,
                    z - 1.2,
                    z + 1.2,
                    solid=False,
                )
            )

    # Outside the walls. Solid, so no corridor may cross a notch and nothing may stand in one.
    for k, (x0, x1, z0) in enumerate(NOTCHES):
        boxes.append(Footprint(f"outside-{k + 1}", x0, x1, z0, BUILDING_SIZE[2]))

    return boxes


class LayoutError(ValueError):
    """A building that cannot physically exist. Raised at build time, never shipped."""


def layout_conflicts(fac: "Facility") -> list[str]:
    """Furniture that overlaps furniture, and corridors that run through furniture.

    Both were previously prevented by comments. The ``_grid_xs`` docstring explains at
    length why no vertical corridor may sit on a bench centreline — an explanation that
    protects the fix only for as long as someone reads it before editing.
    """
    problems: list[str] = []
    boxes = fixed_footprints()

    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            # A hair of slack: touching edges are adjacency, not collision.
            if a.overlaps(b, slack=0.01):
                problems.append(f"furniture overlap: {a.id} and {b.id}")

    yard = {"YARD_SLOT", "GATE"}
    for loc in fac.locations.values():
        if loc.type not in yard and not inside(loc.pos[0], loc.pos[2]):
            problems.append(f"outside the walls: {loc.id} at {loc.pos[0]:.1f},{loc.pos[2]:.1f}")

    for seg in fac.graph.segments():
        if seg.axis == "x":
            s = Footprint("seg", seg.lo, seg.hi, seg.fixed, seg.fixed)
        else:
            s = Footprint("seg", seg.fixed, seg.fixed, seg.lo, seg.hi)
        for box in boxes:
            if not box.solid:
                continue
            # A degenerate rectangle (a line) needs containment, not area overlap.
            if (
                s.x0 <= box.x1
                and box.x0 <= s.x1
                and s.z0 <= box.z1
                and box.z0 <= s.z1
            ):
                problems.append(
                    f"corridor through furniture: {seg.axis}={seg.fixed} crosses {box.id}"
                )

    return problems


# --------------------------------------------------------------------------------------
# Layout as data
# --------------------------------------------------------------------------------------


def layout_json() -> dict:
    """The layout as data, carried in the bundle — the only description the app has.

    This supplies the outline, furniture, corridors, aisle assignments, and yard.
    The bundle stores individual locations separately in ``master.locations``.
    """
    return {
        "profile": PROFILE,
        "buildingSize": list(BUILDING_SIZE),
        "outline": [list(p) for p in outline()],
        "notches": [list(n) for n in NOTCHES],
        "dockIn": DOCK_IN,
        "dockOut": DOCK_OUT,
        "receiving": {k: (list(v) if isinstance(v, tuple) else v) for k, v in RECEIVING.items()},
        "pack": {
            **{k: (list(v) if isinstance(v, tuple) else v) for k, v in PACK.items()},
            # Furniture dimensions travel with the layout: the harness needs them to know
            # a bench is solid, and the renderer needs them to draw one.
            "benchSize": list(PACK_BENCH_SIZE),
            "buildSize": list(PACK_BUILD_SIZE),
            "queueGap": PACK_QUEUE_GAP,
        },
        "packInduct": {k: (list(v) if isinstance(v, tuple) else v) for k, v in PACK_INDUCT.items()},
        "stage": {k: (list(v) if isinstance(v, tuple) else v) for k, v in STAGE.items()},
        "storage": {
            **{k: (list(v) if isinstance(v, tuple) else v) for k, v in STORAGE.items()},
            # Where each rack block ends: short of the back wall, or of a notch.
            "blockTops": [block_top(i) for i in range(STORAGE["aisle_count"])],
            "eachPickAisles": list(EACH_PICK_AISLES),
            "casePickAisles": list(CASE_PICK_AISLES),
        },
        "packStandXs": list(PACK_STAND_XS),
        "charge": {"north": CHARGE_NORTH, "dock": CHARGE_DOCK, "laneGap": CHARGE_LANE_GAP},
        "approach": {
            "dockDx": DOCK_APPROACH_DX,
            "dockZ": DOCK_APPROACH_Z,
            "bayDx": BAY_APPROACH_DX,
            "roadTurnDx": ROAD_TURN_DX,
        },
        "yard": {k: (list(v) if isinstance(v, tuple) else v) for k, v in YARD.items()},
        "corridors": {
            "dock": DOCK_CORRIDOR_Z,
            "front": FRONT_CORRIDOR_Z,
            "mid": MID_CORRIDOR_Z,
            "north": NORTH_CORRIDOR_Z,
            "northRuns": [list(c) for c in north_corridors()],
            "stage": STAGE_CORRIDOR_Z,
            "yardRoad": YARD_ROAD_Z,
        },
        "packQueue": {
            "cols": PACK_QUEUE_COLS,
            "rows": PACK_QUEUE_ROWS,
            "pitchX": PACK_QUEUE_PITCH_X,
            "pitchZ": PACK_QUEUE_PITCH_Z,
        },
        "standClearance": STAND_CLEARANCE,
        "stageLevels": STAGE_LEVELS,
        "stageStand": {"dz": STAGE_STAND_DZ, "every": STAGE_STAND_EVERY},
        "revision": LAYOUT_REVISION,
        **_amr_layout_json(),
        **_asrs_layout_json(),
    }


def _front_end_json() -> dict:
    """The takeaway belt's centreline with its top height, and the sort lanes with their
    stands and pallets: the same in front of a robot module and a shuttle module."""
    return {
        "belt": {
            "width": AMR_BELT_W,
            "clearance": AMR_BELT_CLEAR,
            "path": [list(p) for p in amr_belt_path()],
        },
        "lanes": [
            {
                "x": lane["x"], "kind": lane["kind"], "door": lane["door"], "top": lane["top"], "end": lane["end"],
                "width": AMR_SORT_LANE_W, "drop": AMR_SORT_LANE_DROP, "stand": list(lane["stand"]),
                "pallets": [list(q) for q in lane["pallets"]], "palletSize": list(AMR_SORT_PALLET),
            }
            for lane in amr_sort_lanes()
        ],
    }


def _asrs_layout_json() -> dict:
    """The shuttle module as data; nothing in a building without one, so every
    other layout, and its content hash, is unchanged. The app draws the structure, the lifts,
    the conveyors, the stations and decant from this, and places every tote by it."""
    if ASRS_MODULE is None:
        return {}
    plan = ASRS_MODULE["plan"]
    lo, hi = ASRS_MODULE["blocks"]
    half = STORAGE["bay_depth"]
    stations = []
    for j in range(len(plan["station_xs"])):
        p = asrs_plan.station_points(plan, j)
        stations.append({
            "id": gtp_station_id(j), "x": p["x"], "stand": list(p["stand"]), "port": list(p["port"]),
            "queue": [list(q) for q in p["queue"]], "cartons": [list(c) for c in p["cartons"]],
        })
    decant = []
    for j in range(len(plan["decant_zs"])):
        p = asrs_plan.decant_points(plan, j)
        decant.append({
            "id": decant_station_id(j), "work": list(p["work"]), "queue": [list(q) for q in p["queue"]],
            "stand": list(p["stand"]), "pallet": list(p["pallet"]), "truck": list(p["truck"]),
        })
    return {"asrsModule": {
        "blocks": [lo, hi],
        "storageId": ASRS_STORAGE_ID,
        "extent": [plan["x0"], plan["x1"], plan["z0"], plan["z1"]],
        # Floor inside the module's blocks that has no pallet racking: all of it. The harness
        # and the building's columns read this, as they read a robot module's openings.
        "openings": [[rack_block_x(lo) - half, rack_block_x(hi) + half, plan["z0"], plan["z1"]]],
        "structure": list(plan["structure"]),
        "aisleXs": list(plan["aisle_xs"]),
        "levels": plan["levels"], "positions": plan["positions"], "depths": plan["depths"],
        "levelY0": asrs_plan.LEVEL_Y0, "levelPitch": asrs_plan.LEVEL_PITCH,
        "positionPitch": asrs_plan.POS_PITCH, "depthDx": list(asrs_plan.DEPTH_DX),
        "tote": list(asrs_plan.TOTE),
        "bufferZ": plan["z"]["buffer"],
        "lifts": [
            {"aisle": k, "kind": kind, "x": asrs_plan.lift_x(plan, k, kind), "z": plan["z"]["lift"]}
            for k in range(plan["aisles"]) for kind in ("out", "in")
        ],
        "conveyor": {
            "y": asrs_plan.CONV_Y, "width": asrs_plan.CONV_W,
            # The first run is the loop, closed, the way totes ride it; totes on it keep
            # ``pitch`` apart.
            "pitch": asrs_plan.BELT_PITCH,
            "runs": [[list(p) for p in run] for run in asrs_plan.conveyor_runs(plan)],
        },
        "counter": {"y": asrs_plan.COUNTER_Y, "z": plan["z"]["counter"]},
        "stations": stations,
        "decant": decant,
        "frontEnd": {"stations": [], "queues": [], **_front_end_json(), "apronCorridor": plan["z"]["stand"]},
    }}


def _amr_layout_json() -> dict:
    """The robot module and reserve-only blocks as data; nothing in a building without them,
    so every other layout, and its content hash, is unchanged."""
    out: dict = {}
    if RESERVE_AISLES:
        out["reserveAisles"] = list(RESERVE_AISLES)
    if AMR_MODULE is None:
        return out
    x0, x1, z0, _ = amr_extent()
    sections, gaps = amr_sections()
    lo, hi = AMR_MODULE["blocks"]
    half = STORAGE["bay_depth"]
    blocks = (rack_block_x(lo) - half, rack_block_x(hi) + half)
    out["amrModule"] = {
        "blocks": [lo, hi],
        "pickLevels": AMR_MODULE["levels"],
        "slotsPerLevel": AMR_MODULE["slots"],
        "pickWalkways": [travel_aisle_xs()[w] for w in amr_pick_walkways()],
        "sections": [list(amr_bay_span(faces[0])[:1] + amr_bay_span(faces[-1])[1:]) for faces in sections],
        # Floor inside the module's blocks that has no racking: the apron, and the rows the
        # cross-aisles run along. The harness and the building's columns read these.
        "openings": [
            [blocks[0], blocks[1], z0, amr_bay_span(sections[0][0])[0]],
            *([blocks[0], blocks[1], *amr_bay_span(f)] for f in gaps),
        ],
        "crossAisles": amr_cross_zs(),
        "extent": [x0, x1, z0, STORAGE["z"][1]],
    }
    # Its front end: the stations and their queues, the belt's centreline with its top height,
    # and the sort lanes with their stands and pallets. The app draws them
    # from this.
    out["amrModule"]["inductTables"] = [list(t) for t in amr_station_tables()]
    out["amrModule"]["frontEnd"] = {
        "stations": [{"robot": list(r), "stand": list(st)} for r, st in amr_station_points()],
        "queues": [[list(p) for p in queue] for queue in amr_queue_points()],
        **_front_end_json(),
        "apronCorridor": amr_apron_corridor_z(),
    }
    return out


def layout_with_graph(fac: Facility) -> dict:
    """The layout plus its travel topology — the whole building, as data."""
    return {**layout_json(), "graph": fac.graph.segments_json()}


def content_hash(value: object) -> str:
    """FNV-1a over canonical JSON — the digest the app recomputes over ``meta.layout``.

    JSON has one numeric type, so integral floats are written as integers to match
    JavaScript's ``JSON.stringify``; keys are sorted. A bundle whose layout was edited after
    it was written no longer matches its hash, and the app refuses it.
    """

    def shape(item):
        if isinstance(item, dict):
            return {key: shape(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [shape(child) for child in item]
        if isinstance(item, float) and item.is_integer():
            return int(item)
        return item

    blob = json.dumps(shape(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    h = 0x811C9DC5
    for byte in blob:
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    return f"content-v1:{h:08x}"


def stored_pos(fac: Facility, loc_id: str) -> tuple[float, float, float]:
    """Where stock physically sits at a rack position, as opposed to where you stand.

    A face's position is the operator's stand point, a working clearance out from the rack
    front. The goods are behind that, inside the run, at their level's height. Picking is
    the difference between the two: the case starts here and ends on the machine.
    """
    loc = fac.locations[loc_id]
    x, y, z = loc.pos
    if loc.aisle is None:
        return (x, y, z)
    block_x = rack_block_x(loc.aisle)
    inward = 1.0 if block_x > x else -1.0
    return (x + inward * (STAND_CLEARANCE + STORAGE["bay_depth"] / 2), y, z)


def locations_json(fac: Facility) -> dict:
    return {loc_id: loc.to_json() for loc_id, loc in fac.locations.items()}


def zone_of(fac: Facility, loc_id: str) -> str:
    return fac.locations[loc_id].zone


def reserve_for_face(face: Location, level: int) -> str:
    """The rack-reserve position directly above a floor face — its replen source."""
    return f"{face.id[:-3]}-L{level}"
