"""Where a collection's releases come from.

Named for the capability rather than for the service that happens to provide
it, and in a module of its own so that neither side has to import the other:
whatever keeps a collection current depends on this, and whatever supplies
the releases implements it. A second source, another catalogue or a file
someone maintains by hand, arrives as one more implementation and nothing
above it changes.

Keeping what a fetch found is a separate capability (``cache.py``), because
where releases come from and where a copy of them is kept between processes
are two decisions, and a replay makes only the first.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .release import Release


class AsPublished(tuple[Release, ...]):
    """Releases exactly as the source published them, before anything overlays them.

    A type of its own because a report on what the observed durations and the
    published ones disagree about is worthless run against a tracklist the
    observed ones have already filled in: it would find agreement everywhere
    and say the collection needs no fixing. Only a fetch or a cache of one
    produces one, so the overlaid view cannot be passed by mistake.
    """


class ContactSource(ABC):
    """Where a company's contact block comes from.

    Beside :class:`ReleaseSource` rather than on it, because a replay's
    collection fetches nothing and a fact finder asks about companies and
    not releases.
    """

    @abstractmethod
    async def contact(self, company_id: int) -> str | None:
        """The company's contact block as published, or None where the
        source has none or could not be reached."""
        ...


class ReleaseSource(ABC):
    """A collection's releases, fetchable.

    A fetch is a coroutine, because it is a long wait on somebody else's
    service and the loop has audio to measure meanwhile.
    """

    @abstractmethod
    async def fetch_all(self) -> AsPublished:
        """Every release the collection currently holds."""
        ...

    @abstractmethod
    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        """The collection's newest additions that aren't already known."""
        ...
