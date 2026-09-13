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
from .cache import ReleaseCache
from .collection import Collection, Query
from .durations import DurationCache
from .matching import Reading, find
from .release import Release, TrackRef
from .source import AsPublished, ReleaseSource
from .works import WorkLearning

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
        release_cache: ReleaseCache | None,
        duration_cache: DurationCache,
        config: DiscogsConfig,
        wall_clock: Callable[[], datetime],
        cache_age_s: float = 0.0,
        works: WorkLearning | None = None,
    ):
        """``cache_age_s`` is how long ago ``releases`` were fetched, so the
        first full pass falls due on the TTL from that fetch rather than from
        this start. A process restarted more often than the TTL would
        otherwise never run one. ``works`` lays what is filed under each
        title over the tracklists, and learns it for the titles it lacks."""
        self._source = source
        self._works = works
        self._cache_age_s = cache_age_s
        self._release_cache = release_cache
        self._duration_cache = duration_cache
        self._config = config
        self._wall_clock = wall_clock
        self._published = AsPublished(releases)
        self._generation = 0
        # One tuple, so a reader never sees a new generation beside a stale view.
        self._view = (self._generation, self._overlaid())
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._learn_wake = asyncio.Event()
        self._learner: asyncio.Task[None] | None = None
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

    def find(
        self,
        query: Query,
        threshold: float,
        *,
        preferred_track_ref: TrackRef | None = None,
    ) -> tuple[Reading, ...]:
        return find(
            self._current(),
            query,
            threshold,
            preferred_track_ref=preferred_track_ref,
        )

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        journal.write(
            entries.DurationObserved(
                release_id=release_id, position=position, observed_ms=observed_ms
            )
        )
        # Stamped now rather than when the write gets its turn.
        previous_write, duration_cache, observed_at = (
            self._write,
            self._duration_cache,
            self._wall_clock(),
        )

        async def write() -> None:
            if previous_write is not None:
                await asyncio.gather(previous_write, return_exceptions=True)
            await to_thread(
                duration_cache.record,
                release_id,
                position,
                observed_ms,
                at=observed_at,
            )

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
        # Observed durations first, so what was measured on this pressing
        # outranks anything learned about it.
        overlaid = self._duration_cache.overlay(self._published)
        if self._works is not None:
            overlaid = self._works.overlay(overlaid)
        return tuple(overlaid)

    def _current(self) -> tuple[Release, ...]:
        generation, view = self._view
        if self._generation != generation:
            view = self._overlaid()
            self._view = (self._generation, view)
        return view

    async def __aenter__(self) -> Self:
        if self._source is not None:
            self._worker = asyncio.create_task(self._run(), name="collection-fetch")
        if self._works is not None:
            self._learn_wake.set()
            self._learner = asyncio.create_task(self._learn(), name="works-learn")
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for task in (self._worker, self._learner):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._worker = self._learner = None
        write, self._write = self._write, None
        if write is not None:
            await asyncio.gather(write, return_exceptions=True)

    def next_full_delay(self, *, succeeded: bool) -> float:
        interval_s = self._config.cache_ttl_hours * 3600.0
        if succeeded:
            return interval_s
        return min(_RETRY_AFTER_FAILURE_S, interval_s)

    def first_full_delay(self) -> float:
        """The TTL less the age of what was loaded, and no delay once it has
        expired."""
        return max(0.0, self.next_full_delay(succeeded=True) - self._cache_age_s)

    async def _run(self) -> None:
        next_full = time.monotonic() + self.first_full_delay()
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
                succeeded = await self.fetch_full()
                next_full = time.monotonic() + self.next_full_delay(succeeded=succeeded)
            elif woken:
                await self.fetch_additions()

    async def _learn(self) -> None:
        """What a pass learns reaches the tracklists when the pass ends, as
        what an additions fetch finds does, so a record bought this afternoon
        is matched by its works this afternoon. A pass the source stopped
        runs again after the same interval a failed fetch waits."""
        retry_s: float | None = None
        while True:
            try:
                await asyncio.wait_for(self._learn_wake.wait(), retry_s)
            except TimeoutError:
                pass
            self._learn_wake.clear()
            if self._works is None:
                return
            learned = await self._works.learn(self._published)
            if learned.count:
                self._generation += 1
            retry_s = _RETRY_AFTER_FAILURE_S if learned.stopped else None

    async def fetch_full(self) -> bool:
        """Never run beside another pass: two would swap their collections in
        whichever order they finished."""
        source = self._source
        if source is None:
            return False
        try:
            published = await source.fetch_all()
        except Exception as error:
            journal.write(entries.CollectionFetchFailed.of(error))
            return False
        await self._save(published)
        self._swap(published)
        journal.write(entries.CollectionFetched(releases=len(published)))
        return True

    async def fetch_additions(self) -> bool:
        """Never run beside another pass, like :meth:`fetch_full`."""
        source = self._source
        if source is None:
            return False
        published = self._published
        try:
            added_releases = await source.fetch_added(
                {release.discogs_id for release in published}
            )
        except Exception as error:
            journal.write(entries.CollectionAdditionsFailed.of(error))
            return False
        if not added_releases:
            journal.write(entries.CollectionNoAdditions())
            return False
        all_published = AsPublished((*published, *added_releases))
        await self._save(all_published)
        self._swap(all_published)
        journal.write(
            entries.CollectionAdditions(
                added=len(added_releases),
                releases=tuple(
                    f'{release.artist} — "{release.title}"'
                    for release in added_releases
                ),
            )
        )
        return True

    async def _save(self, published: AsPublished) -> None:
        if self._release_cache is not None:
            await to_thread(self._release_cache.save, published)

    def _swap(self, published: AsPublished) -> None:
        self._published = published
        self._generation += 1
        self._learn_wake.set()
