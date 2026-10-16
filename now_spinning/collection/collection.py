from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Self

from .durations import DurationCache
from .matching import Query, Reading, Readings, find
from .release import Release, TrackRef

if TYPE_CHECKING:
    from types import TracebackType

__all__ = [
    "Collection",
    "InMemoryCollection",
    "Reading",
    "Query",
    "Readings",
]


class Collection(AbstractAsyncContextManager["Collection"], ABC):
    @property
    @abstractmethod
    def releases(self) -> Sequence[Release]: ...

    @property
    @abstractmethod
    def generation(self) -> int:
        """Moves whenever ``releases`` is replaced."""
        ...

    @abstractmethod
    def find(
        self,
        query: Query,
        threshold: float,
        *,
        preferred_track_ref: TrackRef | None = None,
    ) -> tuple[Reading, ...]: ...

    @abstractmethod
    def request_additions(self) -> int | None:
        """The generation to wait past before finding again, or None where
        nothing will come of the request. Returns once the request is queued,
        without waiting on it."""
        ...

    @abstractmethod
    def request_full_fetch(self) -> None: ...

    @abstractmethod
    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Returns without waiting for the disk."""
        ...

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        pass


class InMemoryCollection(Collection):
    def __init__(
        self,
        releases: Sequence[Release],
        duration_cache: DurationCache | None = None,
    ):
        """The observed durations in ``duration_cache`` are laid over
        ``releases`` once, here. An observation is recorded into it on the
        calling thread and reaches no tracklist."""
        self._duration_cache = duration_cache
        self._releases: tuple[Release, ...] = tuple(
            releases if duration_cache is None else duration_cache.overlay(releases)
        )

    @property
    def releases(self) -> Sequence[Release]:
        return self._releases

    @property
    def generation(self) -> int:
        return 0

    def request_additions(self) -> int | None:
        return None

    def request_full_fetch(self) -> None:
        pass

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        if self._duration_cache is not None:
            self._duration_cache.record(release_id, position, observed_ms)

    def find(
        self,
        query: Query,
        threshold: float,
        *,
        preferred_track_ref: TrackRef | None = None,
    ) -> tuple[Reading, ...]:
        return find(
            self._releases,
            query,
            threshold,
            preferred_track_ref=preferred_track_ref,
        )
