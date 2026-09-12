"""The collection, as everything that plays a record sees it.

The interface every caller depends on, and the plain list-backed
implementation. The fuzzy match that answers it is ``matching.py``, and
nothing here knows where the releases came from: ``discogs/`` is what
fetches them and ``live.py`` is what keeps them current.

``Match``, ``Matches``, ``Readings`` and ``Query`` are defined in
``matching.py`` and re-exported here, because they are the vocabulary of
``match`` and a caller of the interface reads them from the interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Self

from .matching import Match, Matches, Query, Readings, find
from .release import Release, TrackRef

if TYPE_CHECKING:
    from types import TracebackType

__all__ = [
    "Collection",
    "InMemoryCollection",
    "Match",
    "Matches",
    "Query",
    "Readings",
]


class Collection(AbstractAsyncContextManager["Collection"], ABC):
    """The records on the shelf, as a session uses them.

    Two implementations: a plain list, and the one a running session reads,
    which fetches more and fills blank durations from what sessions have
    measured. A caller depends on this and never on which it was handed.

    Two invariants hold across both. ``match`` answers from ``releases``, so
    anything that changes the releases changes the matching with them: a match
    made against blank durations and patched afterwards is a different match.
    And nothing outside an implementation replaces ``releases``; a collection
    whose membership changed says so by moving ``generation``.
    """

    @property
    @abstractmethod
    def releases(self) -> Sequence[Release]:
        """The releases matching currently runs against."""
        ...

    @property
    @abstractmethod
    def generation(self) -> int:
        """Bumped whenever the membership of ``releases`` is replaced.

        A caller holding an identification nothing matched remembers this
        value and re-matches once it moves.
        """
        ...

    @abstractmethod
    def match(
        self,
        query: Query,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        """Every release/track a query could be, likeliest first.

        Empty when nothing clears ``threshold``. More than one when the
        collection cannot tell them apart: a song pressed on two records that
        are both on the shelf, or twice on one record. What separates them is
        what plays next, so they are all returned rather than guessed
        between. ``prefer`` is where local tracking has the needle, which an
        ambiguous fingerprint defers to.
        """
        ...

    @abstractmethod
    def request_additions(self) -> int | None:
        """Ask for the collection's newest additions.

        Returns the generation to wait past: the caller holds its
        identification until ``generation`` moves beyond that, then re-matches.
        ``None`` means nothing will come of the request, so there is nothing
        to hold for. Returns as soon as the request is queued, because the
        caller is the analysis loop and cannot wait on Discogs.

        A generation rather than a yes, because a yes is a promise an
        implementation can make without being able to keep it, and a caller
        told yes holds an identification, and journals that it is holding it,
        for a fetch nobody makes.
        """
        ...

    @abstractmethod
    def request_full_fetch(self) -> None:
        """Ask for a full re-fetch, on top of whatever schedule there is."""
        ...

    @abstractmethod
    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Take a track's measured playing time.

        Returns without waiting for the disk, because the caller is a track
        boundary on the analysis loop.
        """
        ...

    async def __aenter__(self) -> Self:
        """Start whatever runs in the background beneath this collection.

        A collection with nothing running inherits both of these rather than
        writing out the empty pair, the way an event sink does.
        """
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop it, and finish what it had in flight."""


class InMemoryCollection(Collection):
    """A list of releases, matchable, and nothing else.

    Nothing here changes: the list is whatever it was built from, the
    generation never moves, and there is no worker to start.
    """

    def __init__(self, releases: Sequence[Release]):
        self._releases: tuple[Release, ...] = tuple(releases)

    @property
    def releases(self) -> Sequence[Release]:
        return self._releases

    @property
    def generation(self) -> int:
        return 0

    def request_additions(self) -> int | None:
        """Nothing fetches, so nothing would come of asking."""
        return None

    def request_full_fetch(self) -> None:
        """Nothing fetches, so there is nothing to ask for."""

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Nothing here keeps durations."""

    def match(
        self,
        query: Query,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        return find(self._releases, query, threshold, prefer=prefer)
