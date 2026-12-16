"""Provenance: where a number came from, in one of four words.

Mirrors ``app/src/twin/provenance.ts``. The order is strongest first, and a value takes the
weakest provenance of its inputs. Attaches to series and collections, never to rows: a
bundle declares it per aspect in ``meta.grounding``.
"""

from __future__ import annotations

PROVENANCE_ORDER: tuple[str, ...] = ("observed", "derived", "modeled", "synthetic")

SITE_ASPECTS: tuple[str, ...] = ("layout", "motion", "timestamps", "inventory", "orders", "resources")
NETWORK_ASPECTS: tuple[str, ...] = (
    "nodes", "lanes", "demand", "days", "leadTimes", "costs", "capacities", "policy",
)


def is_provenance(value: object) -> bool:
    return isinstance(value, str) and value in PROVENANCE_ORDER


def weakest(first: str, *rest: str) -> str:
    """The weakest of several. At least one is required: nothing has no provenance."""
    out = first
    for word in rest:
        if PROVENANCE_ORDER.index(word) > PROVENANCE_ORDER.index(out):
            out = word
    return out


def synthetic_grounding(aspects: tuple[str, ...]) -> dict[str, str]:
    """A generated bundle is synthetic in every aspect."""
    return {aspect: "synthetic" for aspect in aspects}


def grounding_problems(grounding: object, aspects: tuple[str, ...], kind: str) -> list[str]:
    """Why a grounding block is unacceptable, or nothing. Same rules as the loader's."""
    if not isinstance(grounding, dict):
        return ["meta.grounding must be an object of aspect -> provenance"]
    problems: list[str] = []
    for aspect in aspects:
        if aspect not in grounding:
            problems.append(f"meta.grounding.{aspect} is missing")
    for aspect, value in grounding.items():
        if not is_provenance(value):
            problems.append(
                f"meta.grounding.{aspect} is {value!r}; expected one of {', '.join(PROVENANCE_ORDER)}"
            )
        elif kind == "synthetic" and value != "synthetic":
            problems.append(
                f"meta.grounding.{aspect} is {value} on a synthetic bundle; "
                "a generated bundle is synthetic in every aspect"
            )
    return problems
