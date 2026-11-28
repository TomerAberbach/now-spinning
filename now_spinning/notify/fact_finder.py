from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from .. import facts, journal, thread
from ..collection.collection import Collection
from ..collection.places import PlaceLocator
from ..collection.release import Company, Release, by_id
from ..history import History
from ..journal import entries
from ..place import Geography, Place
from ..playback import Fact
from ..units import Units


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
    ) -> list[Fact]:
        """The facts that fired, likeliest first, and empty where nothing is
        worth saying. ``at`` is when the side ended, ``side_started_at`` when
        it went on, and ``history`` the listening history as already read by
        the caller. ``facts.told`` is left to the caller, which journals it
        once the fact goes out."""


class CollectionFactFinder(FactFinder):
    def __init__(
        self,
        collection: Collection,
        *,
        locator: PlaceLocator | None = None,
        home: Place | None = None,
        units: Units = Units.IMPERIAL,
    ):
        """A distance is told only with both ``locator`` and ``home``, and
        written in ``units``."""
        self._collection = collection
        self._locator = locator
        self._home = home
        self._units = units

    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> list[Fact]:
        releases = list(self._collection.releases)
        release = by_id(releases, release_id)
        if release is None:
            journal.write(entries.FactsNothing(reason="not_in_collection"))
            return []
        # The lookups are HTTP coroutines and yield while they wait. Building
        # the context scans the whole collection and the ranking compares
        # titles across it, so both go to a thread.
        geography = (
            None
            if self._locator is None or self._home is None
            else Geography(
                await self._locator.places(_companies(release)), self._home, self._units
            )
        )
        ranked_facts = await thread.to_thread(
            _rank,
            release=release,
            side=side,
            collection=releases,
            history=history,
            now=at,
            side_started_at=side_started_at,
            geography=geography,
        )
        if not ranked_facts:
            journal.write(
                entries.FactsNothing(reason="no_shape_fired", shapes=len(facts.CATALOG))
            )
        return ranked_facts


def _rank(
    *,
    release: Release,
    side: str,
    collection: list[Release],
    history: History,
    now: datetime,
    side_started_at: datetime,
    geography: Geography | None,
) -> list[Fact]:
    return facts.rank(
        facts.FactContext(
            release=release,
            side=side,
            collection=collection,
            history=history,
            now=now,
            side_started_at=side_started_at,
            geography=geography,
        )
    )


def _companies(release: Release) -> list[Company]:
    return [company for role in facts.PLACED_ROLES for company in release.made_by(role)]
