"""The cities a distance is compared with, as scripts/cities.py last copied
them from GeoNames."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ...collection.places import Place, km_between

CITIES_PATH = Path(__file__).parent / "cities.json"


@dataclass(frozen=True)
class City:
    name: str
    """Followed by its state or country where another city in the list shares it."""
    place: Place
    population: int


def city_as_far(
    km: float, home: Place, cities: Sequence[City] | None = None
) -> City | None:
    """A city ``km`` would reach from home: the most populous of ``cities``,
    the listed ones by default, at least half as far and no farther, so the
    name is the likeliest to be known. Short of one, the farthest within
    ``km``. The city nearest home is the one home is in, and is never the
    answer. None where no other city is within ``km``."""
    if cities is None:
        cities = listed_cities()
    if not cities:
        return None
    away = [(city, km_between(city.place, home)) for city in cities]
    nearest, _ = min(away, key=lambda city_away: city_away[1])
    reached = [
        (city, city_km) for city, city_km in away if city != nearest and city_km <= km
    ]
    if not reached:
        return None
    far = [city for city, city_km in reached if city_km >= km * _AT_LEAST]
    if far:
        return max(far, key=lambda city: city.population)
    city, _ = max(reached, key=lambda city_away: city_away[1])
    return city


_AT_LEAST = 0.5
"""Of the distance."""


@cache
def listed_cities() -> tuple[City, ...]:
    listed = json.loads(CITIES_PATH.read_text(encoding="utf-8"))
    return tuple(
        City(name=name, place=Place(latitude, longitude), population=population)
        for name, latitude, longitude, population in listed["cities"]
    )
