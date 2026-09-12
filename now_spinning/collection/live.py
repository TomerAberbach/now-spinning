"""The collection a running session reads.

Three things have to happen to the list of releases loaded at startup, and
they are all here because the order between them is the whole difficulty.

The list is re-fetched while the program runs, or a process that runs for
months never sees a record bought after it booted: the new album is
identified and the match drops it, forever. ``cache_ttl_hours`` only ever
meant anything across restarts; the full pass makes it mean something within
one. A day is still a long time to wait with a record you bought this
afternoon on the turntable, so an unrecognized record can ask for a targeted
pass that looks only at what was added since.

The durations sessions have measured fill the tracks Discogs left blank.
Those fills go into the releases that matching runs *against*, not onto the
match afterwards, because ties break by how close a track's duration sits to
the identified recording's length: patching a match afterwards silently picks
a different track.

And what is written back to the store is the raw fetched view, never the
overlaid one. A measured duration cached there would return on the next
startup looking like one Discogs published, and the report whose job is
spotting that disagreement would call it agreement.

Held as one list and one view of it rather than as collections wrapped around
each other: the overlay is rebuilt when the fetch replaces the list and at no
other time, so an observation reaches the tracklists at the next pass rather
than mid-side, where a duration measured under the record now playing would
arm the timing model beneath it.

Two threads reach this. The analysis loop reads ``releases`` and
``generation``, the identify task matches against the overlaid view on a
thread of its own, and an observation is written on a worker. Every one of
those crosses on a single attribute store, so a reader sees either the old
value whole or the new one, never half of each. A rebuilt overlay is a new
tuple assigned in one store, rather than an edit of the one a match is
scanning. Anything added here has to hold to that: compound updates need a
lock, and there isn't one.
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
from .source import ReleaseSource

if TYPE_CHECKING:
    from types import TracebackType

# How long a failed full pass waits before trying again, rather than the whole
# TTL. A brief nightly network outage is the common failure and it clears in
# minutes, so treating it as "nothing changed today" costs a day of a stale
# collection for no reason. Capped by the TTL, so a short one is never made
# less frequent.
_RETRY_AFTER_FAILURE_S = 900.0


class LiveCollection(Collection):
    """The shelf as a session uses it: kept current, and read through the
    durations sessions have measured.

    ``source`` is where more releases come from and ``store`` is where a
    fetch is kept for the next startup. A replay has neither: it is offline,
    and the collection is whatever the example fixed. With no source nothing
    is fetched and a request for additions is refused, rather than having a
    caller hold an identification for a fetch nobody makes.

    ``wall_clock`` stamps each observed duration with the moment it was
    measured. It is handed in rather than read here so a replay's
    observations are stamped from its own fixed clock.
    """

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
        # The raw fetched view, which is what is written back to the store.
        self._published: tuple[Release, ...] = tuple(releases)
        self._generation = 0
        # The generation the overlaid view was built from, paired with the
        # view. One tuple, so a rebuild is a single store and a reader never
        # sees a fresh generation beside a stale view.
        self._view = (self._generation, self._overlaid())
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._last_request: float | None = None
        self._full_requested = False
        # The observation being written out. Held so the task isn't collected
        # mid-write, and so each write waits for the one before it rather than
        # racing it through the same file.
        self._write: asyncio.Task[None] | None = None

    # -- what a session asks ---------------------------------------------------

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
        """Cache a measured duration without waiting for the disk.

        The write rewrites the whole cache and fsyncs it, which is not
        something a track boundary should stop to do. The moment is read
        here, on the loop, so the stamp is when the boundary happened rather
        than when the write got its turn.
        """
        journal.write(
            entries.DurationObserved(
                release_id=release_id, position=position, observed_ms=observed_ms
            )
        )
        previous, durations, at = self._write, self._durations, self._wall_clock()

        async def write() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            await to_thread(durations.record, release_id, position, observed_ms, at=at)

        self._write = asyncio.create_task(write(), name="durations")

    def request_additions(self) -> int | None:
        """Ask the worker for a targeted pass, and say what to wait past.

        ``None`` when one was too recent, or when nothing is running to
        service it. Returns as soon as the request is queued, because the
        caller is the analysis loop, which cannot wait on Discogs.
        """
        if self._worker is None:
            # Nothing is running, so nothing would come of a request. A
            # generation here would have the caller hold an identification,
            # and journal that it is holding it, for a fetch never made.
            return None
        now = time.monotonic()
        interval_s = self._config.min_additions_interval_s
        if self._last_request is not None and now - self._last_request < interval_s:
            return None
        self._last_request = now
        self._wake.set()
        return self._generation

    def request_full_fetch(self) -> None:
        """Ask the worker for a full pass, on top of the TTL's own."""
        self._full_requested = True
        self._wake.set()

    # -- the overlaid view -----------------------------------------------------

    def _overlaid(self) -> tuple[Release, ...]:
        return tuple(self._durations.overlay(self._published))

    def _current(self) -> tuple[Release, ...]:
        generation, view = self._view
        if self._generation != generation:
            view = self._overlaid()
            self._view = (self._generation, view)
        return view

    # -- keeping it current ----------------------------------------------------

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
            # A duration measured seconds before a shutdown is still worth
            # keeping, and the write is one small file.
            await asyncio.gather(write, return_exceptions=True)

    def next_full_delay(self, *, succeeded: bool) -> float:
        """How long until the next full pass, given how the last one went."""
        interval_s = self._config.cache_ttl_hours * 3600.0
        if succeeded:
            return interval_s
        # A fetch that failed answered nothing, so the TTL has not been served;
        # retry well inside it, but never less often than it asks for.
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
                woken = False  # the TTL came round, nobody asked
            self._wake.clear()
            if time.monotonic() >= next_full or self._full_requested:
                self._full_requested = False
                succeeded = await self.fetch_once()
                next_full = time.monotonic() + self.next_full_delay(succeeded=succeeded)
            elif woken:
                await self.fetch_additions()

    async def fetch_once(self) -> bool:
        """Re-fetch and swap the collection in; False if the fetch failed.

        One of the worker's own passes. Nothing outside calls it while the
        worker is running: two passes in flight would swap two collections
        into place in whichever order they happened to finish.

        A failure leaves the current releases in place. The caller retries
        well before the TTL, and a stale collection still identifies
        everything owned when the process started.
        """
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
        """Append the collection's newest additions; False if the fetch failed.

        The worker's, like :meth:`fetch_once`, and on the same terms.

        Only additive: a release removed from the collection since startup
        stays until the next full pass. Losing a record you no longer own a
        day late costs nothing, and the whole point of this pass is to not
        page the collection to find out.
        """
        source = self._source
        if source is None:
            return False
        known = list(self._published)
        try:
            added = await source.fetch_added({r.discogs_id for r in known})
        except Exception as error:
            journal.write(entries.CollectionAdditionsFailed.of(error))
            return False
        if not added:
            journal.write(entries.CollectionNoAdditions())
            return False
        releases = [*known, *added]
        await self._save(releases)
        self._swap(releases)
        journal.write(
            entries.CollectionAdditions(
                added=len(added),
                releases=tuple(f'{r.artist} — "{r.title}"' for r in added),
            )
        )
        return True

    async def _save(self, releases: Sequence[Release]) -> None:
        """Write the store without stopping the loop for the disk.

        Serializing the whole collection and fsyncing it is tens of
        milliseconds of SD card, which is an audio block or more. What is kept
        is the fetched view, before any observed duration is laid over it.
        """
        if self._store is not None:
            await to_thread(self._store.save, releases)

    def _swap(self, releases: Sequence[Release]) -> None:
        # One assignment each: a match already scanning the old view finishes
        # against it rather than seeing a half-swapped one, and the overlay is
        # rebuilt lazily at the next read.
        self._published = tuple(releases)
        self._generation += 1
