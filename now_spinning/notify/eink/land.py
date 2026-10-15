"""The world's land and country borders, as scripts/land.py last copied them
from Natural Earth."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

LAND_PATH = Path(__file__).parent / "land.json"

STEPS_PER_DEGREE = 10
"""The file keeps each coordinate as a whole number of these steps."""


@dataclass(frozen=True)
class Land:
    outlines: tuple[tuple[tuple[float, float], ...], ...]
    """Each landmass's coast, as longitude and latitude in degrees."""
    borders: tuple[tuple[tuple[float, float], ...], ...]
    """Each border between countries over land."""


@cache
def land() -> Land:
    listed = json.loads(LAND_PATH.read_text(encoding="utf-8"))
    return Land(
        outlines=tuple(_points(line) for line in listed["land"]),
        borders=tuple(_points(line) for line in listed["borders"]),
    )


def _points(line: list[int]) -> tuple[tuple[float, float], ...]:
    return tuple(
        (line[at] / STEPS_PER_DEGREE, line[at + 1] / STEPS_PER_DEGREE)
        for at in range(0, len(line), 2)
    )
