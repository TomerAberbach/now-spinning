"""Three threads reach this: the loop reads ``releases`` and ``generation``, the
identify task runs a find on a thread of its own, and an observation is written
on a worker. There is no lock, so every update here is one attribute store: a
rebuilt overlay is a new tuple assigned once, never an edit of the one a find is
scanning.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Self

from .. import journal
from ..clock import utc_now
from ..config import DiscogsConfig, WrongSecret
from ..journal import entries
from ..progress import Report, unreported
from ..thread import to_thread
from .cache import Fetched, JsonReleaseCache
from .collection import Collection
from .durations import DurationCache
from .release import Release
from .source import AsPublished, ReleaseSource
from .works import WorkCache, WorkLearning

if TYPE_CHECKING:
    from types import TracebackType


class LiveCollection(Collection):
    def __init__(
        self,
        fetched: Fetched,
        *,
        source: ReleaseSource,
        release_cache: JsonReleaseCache,
        duration_cache: DurationCache,
        config: DiscogsConfig,
        works: WorkLearning | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        """``works`` lays what is filed under each title over the tracklists,
        and learns it for the titles it lacks."""
        self._source = source
        self._works = works
        self._release_cache = release_cache
        self._duration_cache = duration_cache
        self._config = config
        self._clock = clock
        self._fetched = fetched
        # On the monotonic clock, so only the age of the cache loaded at start
        # reads the wall clock, which on a Pi is wrong until it syncs. Moved by an
        # additions fetch as well as a full one, since either adds what Discogs
        # lists as added before it.
        self._fetched_t: float | None = (
            None
            if fetched.fetched_at is None
            else self._clock() - fetched.age_s(utc_now())
        )
        self._generation = 0
        self._generation_moved = asyncio.Event()
        # One tuple, so a reader never sees a new generation beside a stale view.
        self._view = (self._generation, self._overlaid())
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._learn_wake = asyncio.Event()
        self._learner: asyncio.Task[None] | None = None
        self._additions_allowed_at = -math.inf
        self._additions_pending = False
        self._full_requested = False
        self._fetch_asked: _Asked | None = None
        self._pass_asked: _Asked | None = None
        # Held so the task is not collected mid-write.
        self._write: asyncio.Task[None] | None = None

    @property
    def releases(self) -> Sequence[Release]:
        view_generation, view = self._view
        # Read before the overlay is built, so a bump while it builds tags the
        # view as stale rather than current.
        generation = self._generation
        if generation != view_generation:
            view = self._overlaid()
            self._view = (generation, view)
        return view

    @property
    def generation(self) -> int:
        return self._generation

    async def wait_past(self, generation: int) -> int:
        while self._generation == generation:
            await self._generation_moved.wait()
        return self._generation

    def _overlaid(self) -> tuple[Release, ...]:
        return overlaid(
            self._fetched.published,
            self._duration_cache,
            None if self._works is None else self._works.cache,
        )

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        previous_write, duration_cache = self._write, self._duration_cache

        async def write() -> None:
            if previous_write is not None:
                await asyncio.gather(previous_write, return_exceptions=True)
            await to_thread(duration_cache.record, release_id, position, observed_ms)

        self._write = asyncio.create_task(write(), name="durations")

    def request_additions(self) -> int | None:
        if self._worker is None:
            return None
        if self._additions_pending:
            return self._generation
        fetched_s_ago = self._fetched_s_ago()
        allowed_in_s = self._additions_allowed_at - self._clock()
        if allowed_in_s > 0:
            journal.write(
                entries.CollectionAdditionsRefused(
                    allowed_in_s=allowed_in_s, fetched_s_ago=fetched_s_ago
                )
            )
            return None
        journal.write(entries.CollectionAdditionsRequested(fetched_s_ago=fetched_s_ago))
        self._additions_pending = True
        self._wake.set()
        return self._generation

    def _fetched_s_ago(self) -> float | None:
        if self._fetched_t is None:
            return None
        return self._clock() - self._fetched_t

    def request_full_fetch(self) -> None:
        self._full_requested = True
        self._wake.set()

    async def fetch_again(self, report: Report) -> str | None:
        """A full fetch, waited for. Answers why it failed, or None. ``report``
        is told how many releases of how many are fetched."""
        if self._worker is None or self._worker.done():
            return "nothing is fetching"
        self._fetch_asked = asked = _Asked(report)
        self.request_full_fetch()
        return await asked.answered_by(self._worker)

    async def learn_again(self, report: Report) -> str | None:
        """A learn pass over every title, however lately learned, waited for.
        Answers why the source stopped it, or None. ``report`` is told how many
        titles and tracklists of how many are asked about."""
        if self._learner is None or self._learner.done():
            return "nothing is learning"
        self._pass_asked = asked = _Asked(report)
        self._learn_wake.set()
        return await asked.answered_by(self._learner)

    async def __aenter__(self) -> Self:
        self._worker = asyncio.create_task(self._run(), name="collection-fetch")
        if self._works is not None:
            self._learn_wake.set()
            self._learner = asyncio.create_task(
                self._learn(self._works), name="works-learn"
            )
        return self

    async def _run(self) -> None:
        next_full = self._clock() + self.first_full_delay()
        while True:
            woken = True
            try:
                async with asyncio.timeout(max(0.0, next_full - self._clock())):
                    await self._wake.wait()
            except TimeoutError:
                woken = False
            self._wake.clear()
            # Read before the fetch, because one that began before a request may
            # miss what the request is for.
            serves_request = self._additions_pending
            succeeded = True
            if self._clock() >= next_full or self._full_requested:
                self._full_requested = False
                # Taken before the fetch, so one asked for during it is
                # answered by the next.
                asked, self._fetch_asked = self._fetch_asked, None
                error = await self.fetch_full(asked.report if asked else unreported)
                if asked is not None:
                    asked.answer(error)
                succeeded = error is None
                next_full = self._clock() + self.next_full_delay(succeeded=succeeded)
            elif woken:
                succeeded = await self.fetch_additions()
            if serves_request:
                self._additions_pending = False
                self._additions_allowed_at = self._clock() + self.next_additions_delay(
                    succeeded=succeeded
                )

    def first_full_delay(self) -> float:
        """The TTL less the age of what was loaded, and no delay once it has
        expired."""
        age_s = self._fetched.age_s(utc_now())
        return max(0.0, self.next_full_delay(succeeded=True) - age_s)

    def next_full_delay(self, *, succeeded: bool) -> float:
        interval_s = self._config.cache_ttl_hours * 3600.0
        if succeeded:
            return interval_s
        return min(_RETRY_AFTER_FAILURE_S, interval_s)

    def next_additions_delay(self, *, succeeded: bool) -> float:
        interval_s = self._config.min_additions_interval_s
        return interval_s if succeeded else min(_ADDITIONS_AFTER_FAILURE_S, interval_s)

    async def fetch_full(self, report: Report = unreported) -> str | None:
        """Answers why it failed, or None. Never run beside another fetch: two
        would swap their collections in whichever order they finished."""
        try:
            published = await self._source.fetch_all(lambda done: report(done, None))
        except Exception as error:
            journal.write(entries.CollectionFetchFailed.of(error))
            return (
                str(error) if isinstance(error, WrongSecret) else type(error).__name__
            )
        await self._swap(Fetched(published, utc_now()))
        self._fetched_t = self._clock()
        journal.write(entries.CollectionFetched(releases=len(published)))
        return None

    async def fetch_additions(self) -> bool:
        """Answers whether it succeeded. Never run beside another fetch, like
        :meth:`fetch_full`."""
        fetched = self._fetched
        try:
            added_releases = await self._source.fetch_added(
                {release.discogs_id for release in fetched.published}
            )
        except Exception as error:
            journal.write(entries.CollectionAdditionsFailed.of(error))
            return False
        self._fetched_t = self._clock()
        if not added_releases:
            journal.write(entries.CollectionNoAdditions())
            return True
        all_published = AsPublished((*fetched.published, *added_releases))
        await self._swap(replace(fetched, published=all_published))
        journal.write(
            entries.CollectionAdditions(
                added=len(added_releases),
                releases=tuple(release.name for release in added_releases),
            )
        )
        return True

    async def _swap(self, fetched: Fetched) -> None:
        await to_thread(self._release_cache.save, fetched)
        self._fetched = fetched
        self._move_generation()
        self._learn_wake.set()

    def _move_generation(self) -> None:
        self._generation += 1
        self._generation_moved.set()
        self._generation_moved = asyncio.Event()

    async def _learn(self, works: WorkLearning) -> None:
        """What a pass learns reaches the tracklists when the pass ends, as
        what an additions fetch finds does, so a record bought this afternoon
        is found by its works this afternoon. A pass the source stopped
        runs again after the same interval a failed fetch waits."""
        retry_s: float | None = None
        while True:
            try:
                async with asyncio.timeout(retry_s):
                    await self._learn_wake.wait()
            except TimeoutError:
                pass
            self._learn_wake.clear()
            asked, self._pass_asked = self._pass_asked, None
            learned = await works.learn(
                self._fetched.published,
                again=asked is not None,
                report=asked.report if asked else unreported,
            )
            if learned.count:
                self._move_generation()
            if asked is not None:
                asked.answer(learned.error)
            retry_s = _RETRY_AFTER_FAILURE_S if learned.stopped else None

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
        if self._works is not None:
            await self._works.aclose()


class _Asked:
    """A fetch or a learn pass someone waits for."""

    def __init__(self, report: Report):
        self.report = report
        self._answer: asyncio.Future[str | None] = (
            asyncio.get_running_loop().create_future()
        )

    def answer(self, error: str | None) -> None:
        # Whoever waited may have been cancelled.
        if not self._answer.done():
            self._answer.set_result(error)

    async def answered_by(self, worker: asyncio.Task[None]) -> str | None:
        """The answer, or why there is none where the worker ends first."""
        await asyncio.wait({self._answer, worker}, return_when=asyncio.FIRST_COMPLETED)
        return self._answer.result() if self._answer.done() else "the worker ended"


_RETRY_AFTER_FAILURE_S = 900.0
"""A brief network outage is the common failure and clears in minutes, so a failed fetch
or a stopped learn pass retries well inside the TTL."""


_ADDITIONS_AFTER_FAILURE_S = 60.0
"""Short enough that a later answer on the same track can ask again."""


def overlaid(
    published: Sequence[Release],
    duration_cache: DurationCache,
    work_cache: WorkCache | None,
) -> tuple[Release, ...]:
    """The releases as a find ranks them. Observed durations go first, so what
    was measured on this pressing outranks anything learned about it."""
    releases = duration_cache.overlay(published)
    if work_cache is not None:
        releases = work_cache.overlay(releases)
    return tuple(releases)
