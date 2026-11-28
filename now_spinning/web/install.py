from __future__ import annotations

import threading

from ..collection.reader import CollectionRead, CollectionReader
from ..config import Config
from ..history import History, HistoryReader
from ..thread import to_thread


class Install:
    """What the listening process keeps in the config directory, read as it is
    now."""

    def __init__(self, config: Config):
        self._collection = CollectionReader(
            config.cache_dir, works=config.musicbrainz.enabled
        )
        self._history = (
            HistoryReader(config.history.dir) if config.history.enabled else None
        )
        # The readers keep what they read, and requests read on threads.
        self._reading = threading.Lock()

    async def collection(self) -> CollectionRead:
        return await to_thread(self._read_collection)

    async def history(self) -> History | None:
        """None where the history is off."""
        return await to_thread(self._read_history)

    def _read_collection(self) -> CollectionRead:
        with self._reading:
            return self._collection.read()

    def _read_history(self) -> History | None:
        with self._reading:
            return None if self._history is None else self._history.read()
