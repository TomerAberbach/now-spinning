from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from .units import Units


@dataclass(frozen=True)
class Place:
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Geography:
    places: Mapping[int, Place]
    home: Place
    units: Units = Units.IMPERIAL

    def distance_to(self, company_id: int) -> str | None:
        """How far the company is from home, written in ``units``."""
        place = self.places.get(company_id)
        return None if place is None else self.units.text(km_between(place, self.home))


def km_between(place: Place, other: Place) -> float:
    lat1, lon1, lat2, lon2 = map(
        math.radians,
        (other.latitude, other.longitude, place.latitude, place.longitude),
    )
    haversine = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))


_EARTH_RADIUS_KM = 6371.0088
