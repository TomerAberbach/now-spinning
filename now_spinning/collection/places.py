from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path

from ..files import as_object, read_json, write_json


@dataclass(frozen=True)
class Place:
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Geography:
    places: Mapping[int, Place]
    home: Place

    def miles_to(self, company_id: int) -> int | None:
        place = self.places.get(company_id)
        return None if place is None else miles_between(place, self.home)


def miles_between(place: Place, home: Place) -> int:
    lat1, lon1, lat2, lon2 = map(
        math.radians, (home.latitude, home.longitude, place.latitude, place.longitude)
    )
    haversine = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    km = 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))
    return round(km / _KM_PER_MILE)


_EARTH_RADIUS_KM = 6371.0088
_KM_PER_MILE = 1.609344


def place_cache_path(cache_dir: Path) -> Path:
    return cache_dir / "places.json"


class Unplaced(Enum):
    UNASKED = "unasked"
    UNPLACEABLE = "unplaceable"


class PlaceCache:
    def __init__(self, path: Path, places: dict[int, Place | None] | None = None):
        self._path = path
        self._places: dict[int, Place | None] = places or {}

    @classmethod
    def read(cls, path: Path) -> PlaceCache:
        places: dict[int, Place | None] = {}
        for key, value in as_object(read_json(path)).items():
            try:
                places[int(key)] = None if value is None else Place(**dict(value))
            except (TypeError, ValueError):
                continue
        return cls(path, places)

    def placed(self, company_ids: Iterable[int]) -> dict[int, Place]:
        return {
            company_id: place
            for company_id in company_ids
            if isinstance(place := self.get(company_id), Place)
        }

    def get(self, company_id: int) -> Place | Unplaced:
        if company_id not in self._places:
            return Unplaced.UNASKED
        place = self._places[company_id]
        return Unplaced.UNPLACEABLE if place is None else place

    def remember(self, company_id: int, place: Place | None) -> None:
        self._places[company_id] = place
        try:
            write_json(
                self._path,
                {
                    str(key): None if value is None else asdict(value)
                    for key, value in self._places.items()
                },
            )
        except OSError:
            # Costs the lookup again next session, not the fact.
            pass
