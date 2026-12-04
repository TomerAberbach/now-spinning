"""The world's land and country borders, as scripts/data/land.py last copied
them from Natural Earth."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

LAND_PATH = Path(__file__).parent / "land.json"

STEPS_PER_DEGREE = 10
"""The file keeps each coordinate as a whole number of these steps."""


@dataclass(frozen=True)
class Line:
    points: tuple[tuple[float, float], ...]
    """Longitude and latitude in degrees."""
    west: float
    east: float
    south: float
    north: float


@dataclass(frozen=True)
class Land:
    outlines: tuple[Line, ...]
    """Each landmass's coast."""
    borders: tuple[Line, ...]
    """Each border between countries over land."""


@cache
def land() -> Land:
    listed = json.loads(LAND_PATH.read_text(encoding="utf-8"))
    return Land(
        outlines=tuple(_line(line) for line in listed["land"]),
        borders=tuple(_line(line) for line in listed["borders"]),
    )


def _line(steps: list[int]) -> Line:
    points = tuple(
        (steps[at] / STEPS_PER_DEGREE, steps[at + 1] / STEPS_PER_DEGREE)
        for at in range(0, len(steps), 2)
    )
    longitudes = [longitude for longitude, _ in points]
    latitudes = [latitude for _, latitude in points]
    return Line(
        points,
        west=min(longitudes),
        east=max(longitudes),
        south=min(latitudes),
        north=max(latitudes),
    )
