from __future__ import annotations

from abc import ABC, abstractmethod

from .release import Release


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
