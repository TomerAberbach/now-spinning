from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from ..files import CacheFile, as_object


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


class PlaceCache:
    def __init__(self, path: Path):
        self._file = CacheFile(path)
        self._places = _parse(self._file.read())

    def asked(self, company_id: int) -> bool:
        """Whether the company was looked up, placed or not."""
        return company_id in self._places

    def placed(self, company_ids: Iterable[int]) -> dict[int, Place]:
        return {
            company_id: place
            for company_id in company_ids
            if (place := self._places.get(company_id)) is not None
        }

    def remember(self, places: Mapping[int, Place | None]) -> None:
        """Add every place given, writing the file once."""
        self._places.update(places)
        self._file.write(
            {
                str(key): None if value is None else asdict(value)
                for key, value in self._places.items()
            }
        )


def _parse(payload: object) -> dict[int, Place | None]:
    """Each entry that reads as a place or as unplaceable, skipping the rest."""
    places: dict[int, Place | None] = {}
    for key, value in as_object(payload).items():
        try:
            places[int(key)] = None if value is None else Place(**dict(value))
        except (TypeError, ValueError):
            continue
    return places
