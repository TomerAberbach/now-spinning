from __future__ import annotations

import asyncio
import math
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .. import journal, thread
from ..files import CacheFile, as_object
from ..journal import entries
from ..progress import Report
from ..units import Units

if TYPE_CHECKING:
    from .geocode import Geocoder
    from .release import Company
    from .source import ContactSource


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


def place_cache_path(cache_dir: Path) -> Path:
    return cache_dir / "places.json"


class PlaceCache:
    def __init__(self, path: Path):
        self._file = CacheFile(path)
        self._places = _parse(self._file.read())
        self._writing = threading.Lock()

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
        """Add every place given, writing the file once. One write at a time,
        because lookups run on threads of their own."""
        with self._writing:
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


PLACES_DEADLINE_S = 20.0
"""How long one call looks companies up. Within the dispatcher's deadline, so a slow
lookup costs a fact its distance and leaves the rest of it."""


FAILURES_ENDING_A_PASS = 3
"""How many lookups in a row fail before the rest are taken to fail the same way. One
company can fail on its own."""


class Places(ABC):
    def __init__(self, place_cache: PlaceCache):
        self._place_cache = place_cache

    def known(self, companies: Iterable[Company]) -> dict[int, Place]:
        """Where the companies already placed are, looking nothing up."""
        return self._place_cache.placed(company.discogs_id for company in companies)

    @abstractmethod
    async def places(
        self, companies: Iterable[Company], *, bounded: bool = True
    ) -> dict[int, Place]:
        """Where the companies are, by company ID, looking up those not yet in
        the cache, for a limited time where ``bounded``. A lookup that
        failed is left out, so it is asked again next time rather than
        remembered as unplaceable, and so is a company that time left
        unasked."""
        ...


class CachedPlaces(Places):
    """The places a cache file held when this was built, and no others: the
    process that keeps the file looks companies up."""

    async def places(
        self, companies: Iterable[Company], *, bounded: bool = True
    ) -> dict[int, Place]:
        return self.known(companies)


class PlaceLocator(Places):
    def __init__(
        self,
        place_cache: PlaceCache,
        *,
        contact_source: ContactSource,
        geocoder: Geocoder,
        deadline_s: float = PLACES_DEADLINE_S,
    ):
        super().__init__(place_cache)
        self._contact_source = contact_source
        self._geocoder = geocoder
        self._deadline_s = deadline_s

    async def places(
        self, companies: Iterable[Company], *, bounded: bool = True
    ) -> dict[int, Place]:
        companies = list(companies)
        try:
            await asyncio.wait_for(
                self._look_up(companies), self._deadline_s if bounded else None
            )
        except TimeoutError:
            journal.write(
                entries.OffloadTimedOut(task="places", waited_s=self._deadline_s)
            )
        return self.known(companies)

    async def _look_up(self, companies: list[Company]) -> None:
        """Remembers each lookup as it finishes, so a deadline, a
        cancellation or another caller asking meanwhile finds those that
        did."""
        for company in _each_once(companies):
            if not self._place_cache.asked(company.discogs_id):
                await self._look_up_one(company)

    async def look_up_again(
        self, companies: Iterable[Company], report: Report
    ) -> str | None:
        """Looks every company up, asked about before or not. Answers why
        lookups kept failing, which ends it, or None. ``report`` is told how
        many companies of how many are looked up."""
        each = _each_once(list(companies))
        failures = 0
        for done, company in enumerate(each, start=1):
            error = await self._look_up_one(company)
            failures = 0 if error is None else failures + 1
            if error is not None and failures == FAILURES_ENDING_A_PASS:
                return error
            report(done, len(each))
        return None

    async def _look_up_one(self, company: Company) -> str | None:
        """Answers why it failed, or None. A place already known is kept where
        none is found."""
        try:
            place = await self._locate(company)
            if place is not None or not self.known([company]):
                await thread.to_thread(
                    self._place_cache.remember, {company.discogs_id: place}
                )
        except Exception as error:
            journal.write(entries.PlaceLookupFailed.of(error, company=company.name))
            return type(error).__name__
        return None

    async def _locate(self, company: Company) -> Place | None:
        contact = await self._contact_source.contact(company.discogs_id)
        place = None if contact is None else await self._geocoder.geocode(contact)
        if place is None:
            journal.write(entries.PlaceUnresolved(company=company.name))
        return place


def _each_once(companies: list[Company]) -> list[Company]:
    """A company credited under two roles is one place."""
    seen: set[int] = set()
    return [
        company
        for company in companies
        if company.discogs_id not in seen and not seen.add(company.discogs_id)
    ]
