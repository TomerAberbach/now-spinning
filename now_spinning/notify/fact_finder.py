from __future__ import annotations

import asyncio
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
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        """``at`` is when the side ended, ``side_started_at`` when it went on,
        and ``history`` the listening history as already read by the caller.
        None where nothing is worth saying."""


PLACES_DEADLINE_S = 20.0
"""How long one ending looks companies up, within the dispatcher's deadline, so a
slow lookup costs the distance and leaves the rest of the fact."""


class PlaceLocator:
    def __init__(
        self,
        home: Place,
        place_cache: PlaceCache,
        *,
        contact_source: ContactSource,
        geocoder: Geocoder,
        deadline_s: float = PLACES_DEADLINE_S,
    ):
        self._home = home
        self._place_cache = place_cache
        self._contact_source = contact_source
        self._geocoder = geocoder
        self._deadline_s = deadline_s

    async def geography(self, companies: list[Company]) -> Geography:
        """Where the companies are, looking up those not yet in the cache for
        ``deadline_s`` at most. A lookup that failed is left out, so it is
        asked again next time rather than remembered as unplaceable, and so
        is a company the deadline left unasked."""
        looked_up = await self._looked_up_by_deadline(companies)
        if looked_up:
            await thread.to_thread(self._place_cache.remember, looked_up)
        return Geography(
            self._place_cache.placed(company.discogs_id for company in companies),
            self._home,
        )

    async def _looked_up_by_deadline(
        self, companies: list[Company]
    ) -> dict[int, Place | None]:
        looked_up: dict[int, Place | None] = {}
        try:
            await asyncio.wait_for(
                self._look_up(companies, looked_up), self._deadline_s
            )
        except TimeoutError:
            journal.write(
                entries.WorkTimedOut(work="places", waited_s=self._deadline_s)
            )
        return looked_up

    async def _look_up(
        self, companies: list[Company], looked_up: dict[int, Place | None]
    ) -> None:
        """Fills ``looked_up`` as each lookup finishes, so a deadline keeps
        those that did."""
        for company in _each_once(companies):
            if self._place_cache.get(company.discogs_id) is not Unplaced.UNASKED:
                continue
            try:
                looked_up[company.discogs_id] = await self._locate(company)
            except Exception as error:
                journal.write(
                    entries.FactsPlaceLookupFailed.of(error, company=company.name)
                )

    async def _locate(self, company: Company) -> Place | None:
        contact = await self._contact_source.contact(company.discogs_id)
        place = None if contact is None else await self._geocoder.geocode(contact)
        if place is None:
            journal.write(entries.FactsPlaceUnresolved(company=company.name))
        return place


def _each_once(companies: list[Company]) -> list[Company]:
    """A company credited under two roles is one place."""
    seen: set[int] = set()
    return [
        company
        for company in companies
        if company.discogs_id not in seen and not seen.add(company.discogs_id)
    ]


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
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        releases = list(self._collection.releases)
        release = by_id(releases, release_id)
        if release is None:
            journal.write(entries.FactsNothing(reason="not_in_collection"))
            return None
        # The lookups are HTTP coroutines and yield while they wait. The
        # ranking compares titles across the whole collection and the files
        # around it fsync, so that goes to a thread.
        geography = (
            None
            if self._locator is None
            else await self._locator.geography(_companies(release))
        )
        fact = await thread.to_thread(
            self._choose,
            release,
            side,
            releases,
            geography,
            history,
            at=at,
            side_started_at=side_started_at,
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
        geography: Geography | None,
        history: History,
        *,
        at: datetime,
        side_started_at: datetime,
    ) -> Fact | None:
        ranked_facts = facts.rank(
            facts.FactContext(
                release=release,
                side=side,
                releases=releases,
                geography=geography,
                plays=history.plays,
                began_at=history.began_at,
                now=at,
                side_started_at=side_started_at,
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
