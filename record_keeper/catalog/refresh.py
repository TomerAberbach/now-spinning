"""Keep the in-memory collection current while the program runs.

The collection is loaded once at startup, so a process that runs for months
never sees a record bought after it booted: ACR identifies the new album and
the collection match drops it, forever. ``cache_ttl_hours`` only ever meant
anything across restarts; this makes it mean something within one.

The re-fetch pages the whole collection through ``discogs_client``, which is
synchronous, so it runs on a task of its own that hands each fetch to a
thread, and swaps the finished list in. Re-applying the observed-duration
overlay is part of the same pass, which is also how durations measured during
this run reach the tracklists that use them.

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
from typing import Protocol

from .. import journal
from ..config import DiscogsConfig
from ..journal import records
from ..models import Release
from ..offload import to_thread
from .discogs import Collection, fetch_collection, fetch_new_releases, save_cache
from .durations import DurationCache

# How long a failed full pass waits before trying again, rather than the whole
# TTL. A nightly network blip is the common failure and it clears in minutes,
# so treating it as "nothing changed today" costs a day of a stale collection
# for no reason. Capped by the TTL, so a short one is never made less frequent.
_RETRY_AFTER_FAILURE_S = 900.0


class Refresher(Protocol):
    """The collection refresh a caller can ask for, as it uses it."""

    @property
    def generation(self) -> int:
        """Bumped on every swap of the collection beneath a caller."""
        ...

    def request_additions(self) -> bool:
        """Ask for a targeted pass; False if one was too recent."""
        ...


class CollectionRefresher:
    """Re-fetches the Discogs collection on the cache's TTL, in the background."""

    def __init__(
        self,
        collection: Collection,
        config: DiscogsConfig,
        token: str,
        durations: DurationCache | None = None,
    ):
        self._collection = collection
        self._config = config
        self._token = token
        self._durations = durations
        self._wake = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        #: Bumped on every successful swap; a caller that remembers the value
        #: it matched against can tell when the collection beneath it changed.
        self.generation = 0
        self._last_request: float | None = None
        self._full_requested = False

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._worker = asyncio.create_task(self._run(), name="collection-refresh")

    async def stop(self, *, timeout: float = 5.0) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None

    def request_additions(self) -> bool:
        """Ask the worker for a targeted pass; False if one was too recent.

        Returns as soon as the request is queued — the caller is the analysis
        loop, which cannot wait on Discogs.
        """
        now = time.monotonic()
        interval_s = self._config.additions_min_interval_s
        if self._last_request is not None and now - self._last_request < interval_s:
            return False
        self._last_request = now
        self._wake.set()
        return True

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

        A failure leaves the current releases in place — the caller retries
        well before the TTL, and a stale collection still identifies
        everything owned when the process started.
        """
        try:
            releases = await to_thread(fetch_collection, self._config, self._token)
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

        Only additive: a release removed from the collection since startup
        stays until the next full pass. Losing a record you no longer own a
        day late costs nothing, and the whole point of this pass is to not
        page the collection to find out.
        """
        known = self._collection.releases
        try:
            added = await to_thread(
                fetch_new_releases,
                self._config,
                self._token,
                {r.discogs_id for r in known},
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
        await to_thread(
            save_cache, self._config.cache_path, releases, self._config.usernames
        )

    def _swap(self, releases: list[Release]) -> None:
        if self._durations is not None:
            releases = self._durations.overlay(releases)
        # One assignment: a match already scanning the old list finishes
        # against it rather than seeing a half-swapped collection.
        self._collection.releases = releases
        self.generation += 1
