"""Where a collection's releases come from, and where they are kept.

Named for the capability rather than for the service that happens to provide
it, and in a module of its own so that neither side has to import the other:
whatever keeps a collection current depends on this, and whatever supplies
the releases implements it. A second source — another catalogue, a file
someone maintains by hand — arrives as one more implementation and nothing
above it changes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .release import Release


class ReleaseSource(ABC):
    """A collection's releases, fetchable and keepable.

    Every call is synchronous and slow — a page of an API, an fsync of the
    cache — so a caller hands each one to a thread.
    """

    @abstractmethod
    def fetch_all(self) -> list[Release]:
        """Every release the collection currently holds."""
        ...

    @abstractmethod
    def fetch_added(self, known_ids: set[int]) -> list[Release]:
        """The collection's newest additions that aren't already known."""
        ...

    @abstractmethod
    def save(self, releases: list[Release]) -> None:
        """Keep these releases for the next process to start."""
        ...
