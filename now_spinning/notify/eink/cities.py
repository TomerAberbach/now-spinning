"""The cities a distance is compared with, as scripts/cities.py last copied
them from GeoNames."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ...collection.places import Place, miles_between

CITIES_PATH = Path(__file__).parent / "cities.json"


@dataclass(frozen=True)
class City:
    name: str
    """Followed by its state or country where another city in the list shares it."""
    place: Place
    population: int


def city_as_far(
    miles: float, home: Place, cities: Sequence[City] | None = None
) -> City | None:
    """The most populous of ``cities``, the listed ones by default, within a
    tenth of ``miles`` of home, so the name is the likeliest to be known. The
    city nearest home is the one home is in, and is never the answer. None
    where no city is that far."""
    if cities is None:
        cities = listed_cities()
    if not cities:
        return None
    away = [(city, miles_between(city.place, home)) for city in cities]
    nearest, _ = min(away, key=lambda city_away: city_away[1])
    tolerance = miles * _TOLERANCE
    return max(
        (
            city
            for city, city_miles in away
            if city != nearest and abs(city_miles - miles) <= tolerance
        ),
        key=lambda city: city.population,
        default=None,
    )


_TOLERANCE = 0.1


@cache
def listed_cities() -> tuple[City, ...]:
    listed = json.loads(CITIES_PATH.read_text(encoding="utf-8"))
    return tuple(
        City(name=name, place=Place(latitude, longitude), population=population)
        for name, latitude, longitude, population in listed["cities"]
    )
