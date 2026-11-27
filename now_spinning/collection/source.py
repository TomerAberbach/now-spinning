from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from .release import Release
from .work import FiledRelease, FiledTrack, Work


class ContactSource(ABC):
    @abstractmethod
    async def contact(self, company_id: int) -> str | None:
        """None where the source has no contact block or no page for the
        company. Raises where the source could not answer."""
        ...


class AsPublished(tuple[Release, ...]):
    """Releases as the source published them. Built only by a fetch or a cache
    of one, never from an overlaid view."""


class ReleaseSource(ABC):
    @abstractmethod
    async def fetch_all(
        self, fetched: Callable[[int], None] = lambda _: None
    ) -> AsPublished:
        """``fetched`` is told the count of releases so far."""
        ...

    @abstractmethod
    async def fetch_added(self, known_ids: set[int]) -> AsPublished: ...


class WorkSourceUnavailable(Exception):
    """The source refused a request past what could be waited out, or could
    not be reached."""


@dataclass(frozen=True)
class WorkSearch:
    works: tuple[Work, ...]
    complete: bool
    """Whether works is every work the source has like the title, rather than as many as
    it serves at once."""


class WorkSource(ABC):
    """Where works come from."""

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
        self, title: str, artist: str | None
    ) -> tuple[FiledRelease, ...]:
        """The releases filed under ``title`` credited to ``artist``, or to
        no one artist where ``artist`` is None."""
        ...

    @abstractmethod
    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]: ...

    async def aclose(self) -> None:  # noqa: B027
        """Release whatever the source holds open. Holds nothing by default."""
