from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .. import facts, journal, thread
from ..collection.collection import Collection
from ..collection.geocode import Geocoder
from ..collection.places import Geography, Place, PlaceCache, Unplaced
from ..collection.release import Company, Release, by_id
from ..collection.source import ContactSource
from ..history import History
from ..history import reader as history_lines
from ..history.facts import write as write_told_fact
from ..journal import entries
from ..playback import Fact


class FactFinder(ABC):
    @abstractmethod
    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History | None = None,
    ) -> Fact | None:
        """``at`` is when the side ended, and ``history`` the listening
        history as already read by the caller, or None to read it here. None
        where nothing is worth saying."""


class PlaceLocator:
    def __init__(
        self,
        home: Place,
        place_cache: PlaceCache,
        *,
        contact_source: ContactSource,
        geocoder: Geocoder,
    ):
        self._home = home
        self._place_cache = place_cache
        self._contact_source = contact_source
        self._geocoder = geocoder

    async def look_up(self, companies: list[Company]) -> list[tuple[int, Place | None]]:
        """What the companies not yet in the cache resolve to. A lookup that
        failed is left out, so it is asked again next time rather than
        remembered as unplaceable."""
        looked_up: list[tuple[int, Place | None]] = []
        for company in _each_once(companies):
            if self._place_cache.get(company.discogs_id) is not Unplaced.UNASKED:
                continue
            try:
                place = await self._locate(company)
            except Exception as error:
                journal.write(
                    entries.FactsPlaceLookupFailed.of(error, company=company.name)
                )
                continue
            looked_up.append((company.discogs_id, place))
        return looked_up

    async def _locate(self, company: Company) -> Place | None:
        contact = await self._contact_source.contact(company.discogs_id)
        place = None if contact is None else await self._geocoder.geocode(contact)
        if place is None:
            journal.write(entries.FactsPlaceUnresolved(company=company.name))
        return place

    def geography(
        self, companies: list[Company], looked_up_places: list[tuple[int, Place | None]]
    ) -> Geography:
        for company_id, place in looked_up_places:
            self._place_cache.remember(company_id, place)
        return Geography(
            self._place_cache.placed(company.discogs_id for company in companies),
            self._home,
        )


class CollectionFactFinder(FactFinder):
    def __init__(
        self,
        collection: Collection,
        *,
        locator: PlaceLocator | None = None,
        history_dir: Path | None = None,
    ):
        self._collection = collection
        self._locator = locator
        self._dir = history_dir

    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History | None = None,
    ) -> Fact | None:
        releases = list(self._collection.releases)
        release = by_id(releases, release_id)
        if release is None:
            journal.write(entries.FactsNothing(reason="not_on_shelf"))
            return None
        # The lookups are HTTP coroutines and yield while they wait. The
        # ranking compares titles across the whole collection and the files
        # around it fsync, so that goes to a thread.
        looked_up_places = (
            []
            if self._locator is None
            else await self._locator.look_up(_companies(release))
        )
        if history is None:
            history = (
                History()
                if self._dir is None
                else await thread.to_thread(history_lines.read, self._dir)
            )
        fact = await thread.to_thread(
            self._choose, release, side, releases, looked_up_places, at, history
        )
        if fact is None:
            journal.write(
                entries.FactsNothing(reason="no_shape_fired", shapes=len(facts.CATALOG))
            )
        return fact

    def _choose(
        self,
        release: Release,
        side: str,
        releases: list[Release],
        looked_up_places: list[tuple[int, Place | None]],
        at: datetime,
        history: History,
    ) -> Fact | None:
        geography = (
            None
            if self._locator is None
            else self._locator.geography(_companies(release), looked_up_places)
        )
        ranked_facts = facts.rank(
            facts.FactContext(
                release=release,
                side=side,
                releases=releases,
                geography=geography,
                plays=history.plays,
                began_at=history.began_at,
                now=at,
                # The machine's zone, so a shape reading the clock reads the
                # listener's.
                zone=at.astimezone().tzinfo,
            ),
            told_facts=history.told_facts,
        )
        if not ranked_facts:
            return None
        self._record(release, ranked_facts, at)
        return ranked_facts[0]

    def _record(self, release: Release, ranked_facts: list[Fact], at: datetime) -> None:
        fact = ranked_facts[0]
        journal.write(
            entries.FactsTold(
                text=fact.text,
                shape=fact.shape,
                group=fact.group,
                passed_over=[
                    {"shape": passed.shape, "group": passed.group}
                    for passed in ranked_facts[1:]
                ],
            )
        )
        if self._dir is not None:
            write_told_fact(
                self._dir,
                release,
                text=fact.text,
                shape=fact.shape,
                group=fact.group,
                at=at,
            )


def _companies(release: Release) -> list[Company]:
    return [company for role in facts.PLACED_ROLES for company in release.made_by(role)]


def _each_once(companies: list[Company]) -> list[Company]:
    """A company credited under two roles is one place."""
    seen: set[int] = set()
    return [
        company
        for company in companies
        if company.discogs_id not in seen and not seen.add(company.discogs_id)
    ]
