"""Standing positions for warehouse workstations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PackStandoffParams:
    #: Clear floor between the bench's long edge and the packer's position, metres. Standing on
    #: the bench's own position puts the packer inside the furniture.
    standoff_m: float = 0.45

    def __post_init__(self):
        if self.standoff_m < 0:
            raise ValueError("standoff_m must not be negative")


def offset(bench_size, params: PackStandoffParams) -> float:
    """Distance from the bench centreline to where the packer stands, along z."""
    return bench_size[2] / 2 + params.standoff_m
