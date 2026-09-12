"""Three threads reach this: the loop reads ``releases`` and ``generation``, the
identify task matches on a thread of its own, and an observation is written on
a worker. There is no lock, so every update here is one attribute store: a
rebuilt overlay is a new tuple assigned once, never an edit of the one a match
is scanning.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Self

from .. import journal
from ..config import DiscogsConfig
from ..journal import entries
from ..thread import to_thread
from .cache import ReleaseStore
from .collection import Collection, Matches, Query
from .durations import DurationCache
from .matching import find
from .release import Release, TrackRef
from .source import AsPublished, ReleaseSource

if TYPE_CHECKING:
    from types import TracebackType

# A brief network outage is the common failure and clears in minutes, so a
# failed pass retries well inside the TTL.
_RETRY_AFTER_FAILURE_S = 900.0


class LiveCollection(Collection):
    def __init__(
        self,
        releases: Sequence[Release],
        *,
        source: ReleaseSource | None,
        store: ReleaseStore | None,
        durations: DurationCache,
        config: DiscogsConfig,
        wall_clock: Callable[[], datetime],
    ):
        self._source = source
        self._store = store
        self._durations = durations
        self._config = config
        self._wall_clock = wall_clock
        self._published = AsPublished(releases)
        self._generation = 0
        # One tuple, so a reader never sees a new generation beside a stale view.
        self._view = (self._generation, self._overlaid())
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._last_request: float | None = None
        self._full_requested = False
        # Held so the task is not collected mid-write.
        self._write: asyncio.Task[None] | None = None

    @property
    def releases(self) -> Sequence[Release]:
        return self._current()

    @property
    def generation(self) -> int:
        return self._generation

    def match(
        self,
        query: Query,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        return find(self._current(), query, threshold, prefer=prefer)

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        journal.write(
            entries.DurationObserved(
                release_id=release_id, position=position, observed_ms=observed_ms
            )
        )
        # Stamped now rather than when the write gets its turn.
        previous, durations, at = self._write, self._durations, self._wall_clock()

        async def write() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            await to_thread(durations.record, release_id, position, observed_ms, at=at)

        self._write = asyncio.create_task(write(), name="durations")

    def request_additions(self) -> int | None:
        if self._worker is None:
            return None
        now = time.monotonic()
        interval_s = self._config.min_additions_interval_s
        if self._last_request is not None and now - self._last_request < interval_s:
            return None
        self._last_request = now
        self._wake.set()
        return self._generation

    def request_full_fetch(self) -> None:
        self._full_requested = True
        self._wake.set()

    def _overlaid(self) -> tuple[Release, ...]:
        return tuple(self._durations.overlay(self._published))

    def _current(self) -> tuple[Release, ...]:
        generation, view = self._view
        if self._generation != generation:
            view = self._overlaid()
            self._view = (self._generation, view)
        return view

    async def __aenter__(self) -> Self:
        if self._source is not None:
            self._worker = asyncio.create_task(self._run(), name="collection-fetch")
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        write, self._write = self._write, None
        if write is not None:
            await asyncio.gather(write, return_exceptions=True)

    def next_full_delay(self, *, succeeded: bool) -> float:
        interval_s = self._config.cache_ttl_hours * 3600.0
        if succeeded:
            return interval_s
        return min(_RETRY_AFTER_FAILURE_S, interval_s)

    async def _run(self) -> None:
        next_full = time.monotonic() + self.next_full_delay(succeeded=True)
        while True:
            woken = True
            try:
                await asyncio.wait_for(
                    self._wake.wait(), max(0.0, next_full - time.monotonic())
                )
            except TimeoutError:
                woken = False
            self._wake.clear()
            if time.monotonic() >= next_full or self._full_requested:
                self._full_requested = False
                succeeded = await self.fetch_once()
                next_full = time.monotonic() + self.next_full_delay(succeeded=succeeded)
            elif woken:
                await self.fetch_additions()

    async def fetch_once(self) -> bool:
        """Never run beside another pass: two would swap their collections in
        whichever order they finished."""
        source = self._source
        if source is None:
            return False
        try:
            releases = await source.fetch_all()
        except Exception as error:
            journal.write(entries.CollectionFetchFailed.of(error))
            return False
        await self._save(releases)
        self._swap(releases)
        journal.write(entries.CollectionFetched(releases=len(releases)))
        return True

    async def fetch_additions(self) -> bool:
        """Never run beside another pass, like :meth:`fetch_once`."""
        source = self._source
        if source is None:
            return False
        known = self._published
        try:
            added = await source.fetch_added({r.discogs_id for r in known})
        except Exception as error:
            journal.write(entries.CollectionAdditionsFailed.of(error))
            return False
        if not added:
            journal.write(entries.CollectionNoAdditions())
            return False
        releases = AsPublished((*known, *added))
        await self._save(releases)
        self._swap(releases)
        journal.write(
            entries.CollectionAdditions(
                added=len(added),
                releases=tuple(f'{r.artist} — "{r.title}"' for r in added),
            )
        )
        return True

    async def _save(self, releases: AsPublished) -> None:
        if self._store is not None:
            await to_thread(self._store.save, releases)

    def _swap(self, releases: AsPublished) -> None:
        self._published = releases
        self._generation += 1
