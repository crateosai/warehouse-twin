"""What one outbound pallet holds.

A pallet of shipping cartons closes on cube or on weight, whichever comes first
(``policy.pallet``). A carton takes the cube of its box, or of its contents where they are
more than the box holds, and weighs what is in it. The floor builds by this rule
(`flows/outbound.py`, `flows/trucks.py`) and the plan counts a truck's pallets by running
its planned cartons through the same rule (`count`, from `flows/release.py` and
`standards.py`). The floor can still build a pallet more than the plan counts: cartons reach
a lane in another order than the plan puts them on, and a pallet closes early when another
truck needs its spot or its truck's cut comes (`flows/trucks.py`).

Freight picked by the case or by the pallet fills a pallet by its item's own pack: a case
takes one share in ``cases_per_pallet`` of a pallet, and a full pallet is that many cases.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import config

#: The shipping carton, outside: length, width and height in metres. One size, as every
#: CARTONIZE event records it (``cartonDims``). The config owns it, to refuse a pallet that
#: cannot take one.
CARTON_DIMS = list(config.SHIPPING_CARTON_M)

#: A pallet's deck stands this high off the floor.
PALLET_DECK = 0.125

_EPS = 1e-9


def limits() -> config.PalletConfig:
    return config.active().policy.pallet


def carton_litres() -> float:
    """The cube a shipping carton takes on a pallet: its box."""
    length, width, height = CARTON_DIMS
    return length * width * height * 1000.0


def carton_cube(contents_litres: float = 0.0) -> float:
    """The cube this carton takes on a pallet: its box, or its contents where they are more
    than the box (an order that is not cartonized rides as one carton, however much it is)."""
    return max(carton_litres(), contents_litres)


@dataclass(frozen=True)
class Stack:
    """How cartons stand on a pallet: column-stacked layers of ``across`` by ``deep``, the
    carton's length along the pallet's, ``layers`` high. ``turned`` when the carton lies with
    its length across the pallet because more fit a layer that way."""

    across: int
    deep: int
    layers: int
    turned: bool

    @property
    def per_layer(self) -> int:
        return self.across * self.deep

    @property
    def places(self) -> int:
        return self.per_layer * self.layers

    def size(self) -> tuple[float, float, float]:
        """A carton as it lies on the pallet: along the pallet's length, up, and across it."""
        length, width, height = CARTON_DIMS
        return (width, height, length) if self.turned else (length, height, width)

    def footprint(self) -> tuple[float, float]:
        """What a full layer covers: along the pallet's length and across it."""
        along, _, depth = self.size()
        return self.across * along, self.deep * depth

    def place(self, slot: int) -> tuple[int, float, float]:
        """The layer of a pallet's ``slot``-th carton, and its centre along and across the
        pallet from the pallet's own centre."""
        layer, at = divmod(slot, self.per_layer)
        along, _, depth = self.size()
        i, j = at % self.across, at // self.across
        return layer, (i - (self.across - 1) / 2) * along, (j - (self.deep - 1) / 2) * depth


def stack() -> Stack:
    """The stack the pallet's footprint and build height give the shipping carton."""
    cfg = limits()
    length, width, height = CARTON_DIMS
    layers = max(1, int(cfg.build_height_m / height + _EPS))
    straight = (int(cfg.length_m / length + _EPS), int(cfg.width_m / width + _EPS))
    turned = (int(cfg.length_m / width + _EPS), int(cfg.width_m / length + _EPS))
    if turned[0] * turned[1] > straight[0] * straight[1]:
        return Stack(turned[0], turned[1], layers, True)
    return Stack(straight[0], straight[1], layers, False)


@dataclass
class Load:
    """What is on a pallet as it builds."""

    cartons: int = 0
    litres: float = 0.0
    kg: float = 0.0

    def takes(self, litres: float, kg: float) -> bool:
        """Whether this carton fits. An empty pallet takes any carton: freight is never left
        with no pallet to go on."""
        if self.cartons == 0:
            return True
        cfg = limits()
        return (
            self.cartons < stack().places
            and self.litres + litres <= cfg.litres + _EPS
            and self.kg + kg <= cfg.max_kg + _EPS
        )

    def add(self, litres: float, kg: float) -> None:
        self.cartons += 1
        self.litres += litres
        self.kg += kg

    def full(self) -> bool:
        """No room for another carton of the smallest size: the pallet closes on this one.
        A pallet near its weight limit closes when the next carton does not fit."""
        return self.cartons >= stack().places or self.litres + carton_litres() > limits().litres + _EPS


def count(cartons) -> int:
    """The pallets these cartons make, each ``(litres, kilograms)``, put on in this order by
    the rule the floor builds by. The plan's count of a truck's pallets."""
    pallets, load = 0, None
    for litres, kg in cartons:
        if load is None or not load.takes(litres, kg):
            pallets += 1
            load = Load()
        load.add(litres, kg)
        if load.full():
            load = None
    return pallets


def needed(cartons: int, kg: float) -> int:
    """The pallets a number of shipping cartons of this total weight make, where the cartons
    are known as a number and not one by one: whole cartons to a pallet by cube, and by weight
    at their mean. A single carton is one pallet whatever it weighs, as on the floor."""
    if cartons <= 0:
        return 0
    cfg = limits()
    by_cube = max(1, min(stack().places, int(cfg.litres / carton_litres() + _EPS)))
    by_weight = max(1, int(cfg.max_kg * cartons / kg + _EPS)) if kg > 0 else by_cube
    return math.ceil(cartons / min(by_cube, by_weight))


def contents(skus: dict, picks) -> tuple[float, float]:
    """The litres and kilograms of ``(sku id, units)`` pairs."""
    litres = kg = 0.0
    for sku_id, units in picks:
        sku = skus[sku_id]
        litres += units * sku.dims[0] * sku.dims[1] * sku.dims[2] * 1000.0
        kg += units * sku.weight
    return litres, kg


def case_share(sku, units: int) -> float:
    """The share of a pallet these units take as whole cases of their item."""
    cases = math.ceil(units / max(1, sku.units_per_case))
    return cases / max(1, sku.cases_per_pallet)


def pallet_units(sku) -> int:
    """The units on one full pallet of the item."""
    return max(1, sku.cases_per_pallet) * max(1, sku.units_per_case)
