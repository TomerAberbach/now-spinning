"""Keep the in-memory collection current while the program runs.

The collection is loaded once at startup, so a process that runs for months
never sees a record bought after it booted: the new album is identified and
the collection match drops it, forever. ``cache_ttl_hours`` only ever meant
anything across restarts; this makes it mean something within one.

The re-fetch pages the whole collection through ``discogs_client``, which is
synchronous, so it runs on a task of its own that hands each fetch to a
thread, and swaps the finished list in.

What it fetches is the raw Discogs view, and stays that way: an overlay of
measured durations belongs above this, because these are the releases written
back to the collection cache, and a duration this session observed must not
land there looking like one Discogs published.

A day is still a long time to wait with a record you bought this afternoon on
the turntable, so an unrecognized record can also ask for a targeted pass
(``request_additions``) that looks only at what was added since. Both passes
bump ``generation``, which is how a caller learns the collection it matched
against has been replaced.
"""

from __future__ import annotations

import asyncio
import time
import traceback
from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol, Self

from .. import journal
from ..config import DiscogsConfig
from ..identify.identification import Identification
from ..journal import records
from ..thread import to_thread
from .collection import Collection, InMemoryCollection, Match
from .release import Release, TrackRef

if TYPE_CHECKING:
    from types import TracebackType

# How long a failed full pass waits before trying again, rather than the whole
# TTL. A brief nightly network outage is the common failure and it clears in
# minutes, so treating it as "nothing changed today" costs a day of a stale
# collection for no reason. Capped by the TTL, so a short one is never made
# less frequent.
_RETRY_AFTER_FAILURE_S = 900.0


class ReleaseSource(Protocol):
    """Where a collection's releases come from, and where they are kept.

    Every call is synchronous and slow — a page of Discogs, an fsync of the
    cache — so each one is handed to a thread. A source is what this is
    refreshing *from*, rather than the credentials it would take to go and
    find one, so nothing here names Discogs.
    """

    def fetch_all(self) -> list[Release]:
        """Every release the collection currently holds."""
        ...

    def fetch_added(self, known_ids: set[int]) -> list[Release]:
        """The collection's newest additions that aren't already known."""
        ...

    def save(self, releases: list[Release]) -> None:
        """Keep these releases for the next process to start."""
        ...


class RefreshingCollection:
    """A collection that re-fetches itself while the program runs.

    Wraps the collection it started with and replaces it wholesale on every
    successful pass: full on the cache's TTL, on demand, and targeted when an
    unrecognized record asks. Inert until entered — with no worker running, a
    request for additions is a promise nothing can keep, so it is refused.

    It takes the plain list-backed collection and nothing else, because
    replacing wholesale is exactly what it does: handed a collection that
    overlays another, the first pass would drop the overlay on the floor and
    the session would silently lose every duration it had measured. So this
    goes below the overlay, and the types say so.
    """

    def __init__(
        self,
        collection: InMemoryCollection,
        source: ReleaseSource,
        config: DiscogsConfig,
    ):
        self._current: Collection = collection
        self._source = source
        self._config = config
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._generation = 0
        self._last_request: float | None = None
        self._full_requested = False

    # -- the collection --------------------------------------------------------

    @property
    def releases(self) -> Sequence[Release]:
        return self._current.releases

    @property
    def generation(self) -> int:
        return self._generation

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Match | None:
        return self._current.match(ident, threshold, prefer=prefer)

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Nothing here keeps durations, and nothing below here does either.

        The overlay that does sits above this and takes the observation before
        it can get here. Forwarding would look like the measurement being
        passed along and end at the list-backed collection, which drops it.
        """

    async def __aenter__(self) -> Self:
        await self._current.__aenter__()
        self._worker = asyncio.create_task(self._run(), name="collection-refresh")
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
        await self._current.__aexit__(exc_type, exc_value, traceback)

    def request_additions(self) -> int | None:
        """Ask the worker for a targeted pass, and say what to wait past.

        ``None`` when one was too recent, or when nothing is running to
        service it. Returns as soon as the request is queued — the caller is
        the analysis loop, which cannot wait on Discogs.
        """
        if self._worker is None:
            # Nothing is running, so nothing would come of a request. A
            # generation here would have the caller hold an identification,
            # and journal that it is holding it, for a fetch never made.
            return None
        now = time.monotonic()
        interval_s = self._config.additions_min_interval_s
        if self._last_request is not None and now - self._last_request < interval_s:
            return None
        self._last_request = now
        self._wake.set()
        return self._generation

    def request_full_refresh(self) -> None:
        """Ask the worker for a full pass, on top of the TTL's own."""
        self._full_requested = True
        self._wake.set()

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
                succeeded = await self.refresh_once()
                next_full = time.monotonic() + self.next_full_delay(succeeded=succeeded)
            elif woken:
                await self.refresh_additions()

    async def refresh_once(self) -> bool:
        """Re-fetch and swap the collection in; False if the fetch failed.

        One of the worker's own passes. Nothing outside calls it while the
        worker is running: two passes in flight would swap two collections
        into place in whichever order they happened to finish.

        A failure leaves the current releases in place — the caller retries
        well before the TTL, and a stale collection still identifies
        everything owned when the process started.
        """
        try:
            releases = await to_thread(self._source.fetch_all)
        except Exception as error:
            journal.write(
                records.CollectionRefreshFailed(
                    error=repr(error), traceback=traceback.format_exc()
                )
            )
            return False
        await self._save(releases)
        self._swap(releases)
        journal.write(records.CollectionRefreshed(releases=len(releases)))
        return True

    async def refresh_additions(self) -> bool:
        """Append the collection's newest additions; False if the fetch failed.

        The worker's, like :meth:`refresh_once`, and on the same terms.

        Only additive: a release removed from the collection since startup
        stays until the next full pass. Losing a record you no longer own a
        day late costs nothing, and the whole point of this pass is to not
        page the collection to find out.
        """
        known = list(self._current.releases)
        try:
            added = await to_thread(
                self._source.fetch_added, {r.discogs_id for r in known}
            )
        except Exception as error:
            journal.write(
                records.CollectionAdditionsFailed(
                    error=repr(error), traceback=traceback.format_exc()
                )
            )
            return False
        if not added:
            journal.write(records.CollectionNoAdditions())
            return False
        releases = [*known, *added]
        await self._save(releases)
        self._swap(releases)
        journal.write(
            records.CollectionAdditions(
                added=len(added),
                releases=tuple(f'{r.artist} — "{r.title}"' for r in added),
            )
        )
        return True

    async def _save(self, releases: list[Release]) -> None:
        """Write the collection cache without stopping the loop for the disk.

        Serializing the whole collection and fsyncing it is tens of
        milliseconds of SD card, which is an audio block or more.
        """
        await to_thread(self._source.save, releases)

    def _swap(self, releases: list[Release]) -> None:
        # One assignment: a match already scanning the old collection finishes
        # against it rather than seeing a half-swapped one.
        self._current = InMemoryCollection(releases)
        self._generation += 1
