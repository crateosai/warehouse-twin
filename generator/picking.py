"""Pick methodology — how order lines become tours.

Sequencing (``routing.py``) decides what order a tour's stops are visited in. This decides
something upstream of that: whether a tour serves one order or several. The two compose,
and the demo point is that they trade against each other.

* ``discrete`` — one tour per order. The most travel per line and no sortation at all.
* ``batch`` — one picker collects several orders into one tote and the split happens at
  pack. Travel per line collapses; the pack step grows, because the packer now sorts.
* ``cluster`` — the same trip with the orders kept apart on the cart, one tote per order.
  No downstream sortation, but the picker pays the sort at every face instead.

The work does not disappear when you batch; it moves. That is what a comparison shows and
what a spreadsheet usually misses.

Batching is by aisle affinity, not by arrival order. Grouping orders that happen to be
adjacent in the wave saves nothing — the saving comes from orders whose picks are near each
other, which is what a WMS batches on. The centroid aisle is a cheap, honest proxy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import config


METHODS = ("discrete", "batch", "cluster")


@dataclass(frozen=True)
class Tour:
    """One trip onto the floor, serving one or more orders.

    ``sort_at`` says where the cost of mixing orders lands: ``"none"`` for a single-order
    tour, ``"pack"`` when a batched tote is split downstream, ``"face"`` when the picker
    sorts to the cart as they go.
    """

    orders: tuple
    lines_of: dict
    sort_at: str = "none"

    @property
    def primary(self):
        """The order a tour is named for — its first, deterministically."""
        return self.orders[0]

    @property
    def is_multi(self) -> bool:
        return len(self.orders) > 1

    def all_lines(self) -> list:
        return [line for order in self.orders for line in self.lines_of[order.id]]


def _centroid_aisle(ctx, lines) -> float:
    aisles = []
    for line in lines:
        slot = ctx.master.slot_of_sku.get(line.sku)
        if slot is not None:
            aisles.append(slot.aisle)
    return sum(aisles) / len(aisles) if aisles else -1.0


def plan_tours(ctx, orders: Sequence, lines_by_order: dict) -> list[Tour]:
    """Group orders into tours under the active pick methodology.

    ``lines_by_order`` holds only the lines this lane owns, so batching an each-pick wave
    never accidentally sweeps a case line onto the same cart.
    """
    method = config.active().policy.picking.method
    working = [o for o in orders if lines_by_order.get(o.id)]
    if not working:
        return []

    if method == "discrete":
        return [Tour(orders=(o,), lines_of={o.id: lines_by_order[o.id]}) for o in working]

    cfg = config.active().policy.picking
    size = cfg.batch_size
    sort_at = "pack"
    if method == "cluster":
        # A cart has a fixed number of positions and one order goes in each, so the
        # methodology cannot batch past the equipment. This is a real constraint, not a
        # guard: it is why cluster picking tops out where batch picking does not.
        size = min(size, cfg.max_cart_positions)
        sort_at = "face"

    ordered = sorted(
        working,
        key=lambda o: (_centroid_aisle(ctx, lines_by_order[o.id]), o.id),
    )
    tours = []
    for start in range(0, len(ordered), max(1, size)):
        group = tuple(ordered[start : start + max(1, size)])
        tours.append(
            Tour(
                orders=group,
                lines_of={o.id: lines_by_order[o.id] for o in group},
                sort_at=sort_at if len(group) > 1 else "none",
            )
        )
    return tours


def sort_penalty_ms(tour: Tour, where: str) -> int:
    """Extra handling this tour owes at ``where`` — ``"face"`` or ``"pack"``.

    Charged per *additional* order, because the first one costs nothing extra: a tour
    serving one order sorts nothing wherever it goes.
    """
    if tour.sort_at != where or not tour.is_multi:
        return 0
    return config.active().policy.picking.batch_sort_ms * (len(tour.orders) - 1)
