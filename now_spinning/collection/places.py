"""Where a company is, and how far that is from the turntable.

Discogs gives a release the companies that made it and gives a company a
page with an address on it, and a geocoder turns the address into a point
(:mod:`now_spinning.collection.geocode`). What is here is what is done with
the point: measuring it against the turntable, and keeping every answer
forever, because a pressing plant does not move and a shelf of fifty
records names about twenty of them.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path

from ..files import as_object, read_json, write_json

_EARTH_RADIUS_KM = 6371.0088
_KM_PER_MILE = 1.609344


@dataclass(frozen=True)
class Place:
    """Where something is."""

    latitude: float
    longitude: float


@dataclass(frozen=True)
class Home:
    """Where the turntable is."""

    latitude: float
    longitude: float


def miles_between(place: Place, home: Home) -> int:
    """Whole miles from a place to the turntable, over the great circle."""
    lat1, lon1, lat2, lon2 = map(
        math.radians, (home.latitude, home.longitude, place.latitude, place.longitude)
    )
    haversine = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    km = 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))
    return round(km / _KM_PER_MILE)


@dataclass(frozen=True)
class Geography:
    """Where the places a record names are, and where the turntable is.

    One value rather than two, because a distance takes both ends: places
    with nowhere to measure from, or a home with nothing placed, each answer
    no distance.
    """

    places: Mapping[int, Place]
    home: Home

    def miles_to(self, company_id: int) -> int | None:
        """How far a company is from the turntable, where it has been placed."""
        place = self.places.get(company_id)
        return None if place is None else miles_between(place, self.home)


class Unplaced(Enum):
    """What a book answers for a company it holds no place for.

    A company that was looked up and could not be placed is held apart from
    one nobody has asked about, so a plant with no usable address is asked
    about once rather than at the end of every side it pressed.
    """

    UNASKED = "unasked"
    UNPLACEABLE = "unplaceable"


class PlaceBook:
    """Every company this install has looked up, and what it found."""

    def __init__(self, path: Path, places: dict[int, Place | None] | None = None):
        self._path = path
        self._places: dict[int, Place | None] = places or {}

    @classmethod
    def read(cls, path: Path) -> PlaceBook:
        """What the file holds, or an empty book where it holds nothing.

        A file that will not parse is an empty book rather than an error:
        the cost of losing it is the lookups again, and the cost of raising
        is a session that will not start.
        """
        places: dict[int, Place | None] = {}
        for key, value in as_object(read_json(path)).items():
            try:
                places[int(key)] = None if value is None else Place(**dict(value))
            except (TypeError, ValueError):
                continue
        return cls(path, places)

    def get(self, company_id: int) -> Place | Unplaced:
        """Where the company is, or why the book cannot say."""
        if company_id not in self._places:
            return Unplaced.UNASKED
        place = self._places[company_id]
        return Unplaced.UNPLACEABLE if place is None else place

    def placed(self, company_ids: Iterable[int]) -> dict[int, Place]:
        """The places of whichever of these companies have one."""
        return {
            company_id: place
            for company_id in company_ids
            if isinstance(place := self.get(company_id), Place)
        }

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
            # The lookup still stands for this session; the next one asks
            # again. A place nobody can write down must not cost a fact.
            pass
