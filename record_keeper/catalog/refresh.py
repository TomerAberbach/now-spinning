"""Keep the in-memory collection current while the program runs.

The collection is loaded once at startup, so a process that runs for months
never sees a record bought after it booted: ACR identifies the new album and
the collection match drops it, forever. ``cache_ttl_hours`` only ever meant
anything across restarts; this makes it mean something within one.

The re-fetch pages the whole collection, so it runs on a worker of its own and
swaps the finished list in. Re-applying the observed-duration overlay is part
of the same pass, which is also how durations measured during this run reach
the tracklists that use them.
"""

from __future__ import annotations

import logging
import threading

from ..config import DiscogsConfig
from .discogs import Collection, fetch_collection, save_cache
from .durations import DurationCache

log = logging.getLogger("record_keeper")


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
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="collection-refresh", daemon=True
        )
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
        interval_s = self._config.cache_ttl_hours * 3600.0
        while not self._stop.wait(interval_s):
            self.refresh_once()

    def refresh_once(self) -> bool:
        """Re-fetch and swap the collection in; False if the fetch failed.

        A failure leaves the current releases in place — the next pass tries
        again, and a stale collection still identifies everything owned when
        the process started.
        """
        try:
            releases = fetch_collection(self._config, self._token)
        except Exception:
            log.warning("Collection refresh failed; keeping the current one")
            log.debug("Collection refresh error", exc_info=True)
            return False
        save_cache(self._config.cache_path, releases, self._config.usernames)
        if self._durations is not None:
            releases = self._durations.overlay(releases)
        # One assignment: a match already scanning the old list finishes
        # against it rather than seeing a half-swapped collection.
        self._collection.releases = releases
        log.info("Refreshed Discogs collection: %d releases", len(releases))
        return True
