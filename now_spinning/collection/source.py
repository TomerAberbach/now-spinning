from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from .release import Release
from .work import FiledTrack, ReleaseListing, Work


class AsPublished(tuple[Release, ...]):
    """Releases as the source published them. Built only by a fetch or a cache
    of one, never from an overlaid view."""


class ContactSource(ABC):
    @abstractmethod
    async def contact(self, company_id: int) -> str | None:
        """None where the source has no contact block or could not be reached."""
        ...


class ReleaseSource(ABC):
    @abstractmethod
    async def fetch_all(self) -> AsPublished: ...

    @abstractmethod
    async def fetch_added(self, known_ids: set[int]) -> AsPublished: ...


@dataclass(frozen=True)
class WorkSearch:
    """``complete`` is whether ``works`` is every work the source has like
    the title, rather than as many as it serves at once."""

    works: tuple[Work, ...]
    complete: bool


class WorkSourceUnavailable(Exception):
    """The source refused a request past what could be waited out."""


class WorkLookup(ABC):
    """One open connection to where works come from, for a pass of lookups."""

    @abstractmethod
    async def works_named(self, title: str) -> WorkSearch:
        """The works filed under ``title`` or one of its other names."""
        ...

    @abstractmethod
    async def artists_named(self, name: str) -> tuple[tuple[str, ...], ...]:
        """The artists filed under ``name`` in any language, best first, each
        as every name they are filed under."""
        ...

    @abstractmethod
    async def releases_titled(
        self, title: str, artist: str
    ) -> tuple[ReleaseListing, ...]:
        """The releases filed under ``title`` credited to ``artist``."""
        ...

    @abstractmethod
    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]: ...


class WorkSource(ABC):
    @abstractmethod
    def opened(self) -> AbstractAsyncContextManager[WorkLookup]: ...
