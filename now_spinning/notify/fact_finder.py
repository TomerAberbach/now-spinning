from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .. import facts, history, journal, thread
from ..collection.collection import Collection
from ..collection.geocode import Geocoder
from ..collection.places import Geography, Place, PlaceCache, Unplaced
from ..collection.release import Company, Release, by_id
from ..collection.source import ContactSource
from ..history import History
from ..history import facts as told_facts
from ..journal import entries
from ..playback import Fact


class FactFinder(ABC):
    @abstractmethod
    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        """``at`` is when the side ended. None where nothing is worth saying."""


class PlaceLocator:
    def __init__(
        self,
        home: Place,
        book: PlaceCache,
        *,
        contacts: ContactSource,
        geocoder: Geocoder,
    ):
        self._home = home
        self._book = book
        self._contacts = contacts
        self._geocoder = geocoder

    async def look_up(self, companies: list[Company]) -> list[tuple[int, Place | None]]:
        return [
            (company.discogs_id, await self._locate(company))
            for company in companies
            if self._book.get(company.discogs_id) is Unplaced.UNASKED
        ]

    async def _locate(self, company: Company) -> Place | None:
        contact = await self._contacts.contact(company.discogs_id)
        place = None if contact is None else await self._geocoder.geocode(contact)
        if place is None:
            journal.write(entries.FactsPlaceUnresolved(company=company.name))
        return place

    def geography(
        self, companies: list[Company], looked_up: list[tuple[int, Place | None]]
    ) -> Geography:
        for company_id, place in looked_up:
            self._book.remember(company_id, place)
        return Geography(
            self._book.placed(company.discogs_id for company in companies), self._home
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

    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        shelf = list(self._collection.releases)
        release = by_id(shelf, release_id)
        if release is None:
            journal.write(entries.FactsNothing(reason="not_on_shelf"))
            return None
        # The lookups are HTTP coroutines and yield while they wait. The
        # ranking compares titles across the whole shelf and the files around
        # it fsync, so that goes to a thread.
        looked_up = (
            []
            if self._locator is None
            else await self._locator.look_up(_companies(release))
        )
        fact = await thread.to_thread(self._choose, release, side, shelf, looked_up, at)
        if fact is None:
            journal.write(
                entries.FactsNothing(reason="no_shape_fired", shapes=len(facts.CATALOG))
            )
        return fact

    def _choose(
        self,
        release: Release,
        side: str,
        shelf: list[Release],
        looked_up: list[tuple[int, Place | None]],
        at: datetime,
    ) -> Fact | None:
        geography = (
            None
            if self._locator is None
            else self._locator.geography(_companies(release), looked_up)
        )
        archive = History() if self._dir is None else history.read(self._dir)
        ranked = facts.rank(
            facts.FactContext(
                release=release,
                side=side,
                shelf=shelf,
                geography=geography,
                plays=archive.records,
                began_at=archive.began_at,
                now=at,
                # The machine's zone, so a shape reading the clock reads the
                # listener's.
                zone=at.astimezone().tzinfo,
            ),
            told=archive.told,
        )
        if not ranked:
            return None
        self._record(release, ranked, at)
        return ranked[0]

    def _record(self, release: Release, ranked: list[Fact], at: datetime) -> None:
        chosen = ranked[0]
        journal.write(
            entries.FactsTold(
                text=chosen.text,
                shape=chosen.shape,
                group=chosen.group,
                passed_over=[
                    {"shape": fact.shape, "group": fact.group} for fact in ranked[1:]
                ],
            )
        )
        if self._dir is not None:
            told_facts.write(
                self._dir,
                release,
                text=chosen.text,
                shape=chosen.shape,
                group=chosen.group,
                at=at,
            )


def _companies(release: Release) -> list[Company]:
    return [c for role in facts.PLACED_ROLES for c in release.made_by(role)]
