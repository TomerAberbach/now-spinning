from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import journal, thread
from ..history import History, read
from ..journal import entries
from ..playback import Fact, PlaybackEnded, RecordEnded, SideEnded, SuggestedRelease
from .fact_finder import FactFinder
from .recommender import Recommender
from .sinks import Enricher


class EndingEnricher(Enricher):
    """``history_dir`` is where the listening history is, read once per
    ending and handed to the finder and the recommender, or None where each
    reads its own."""

    def __init__(
        self,
        *,
        fact_finder: FactFinder | None = None,
        recommender: Recommender | None = None,
        history_dir: Path | None = None,
    ):
        self._fact_finder = fact_finder
        self._recommender = recommender
        self._history_dir = history_dir

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded] | None:
        # An ending whose record is in doubt names the likeliest of two
        # pressings, and a fact or a suggestion about that one would be about
        # a record that may not have played.
        match event.ending:
            case SideEnded(settled=True) if self._fact_finder is not None:
                return self._side_ended(event)
            case RecordEnded(settled=True) if (
                self._fact_finder is not None or self._recommender is not None
            ):
                return self._record_ended(event)
            case _:
                return None

    async def _side_ended(self, event: PlaybackEnded) -> PlaybackEnded:
        ending = event.ending
        assert isinstance(ending, SideEnded)
        history = await self._history()
        fact = await self._fact(
            ending.release_id, ending.side, event.occurred_at, history
        )
        return replace(event, ending=replace(ending, fact=fact))

    async def _record_ended(self, event: PlaybackEnded) -> PlaybackEnded:
        ending = event.ending
        assert isinstance(ending, RecordEnded)
        at = event.occurred_at
        history = await self._history()
        fact, suggestion = await asyncio.gather(
            self._fact(ending.release_id, ending.side, at, history),
            self._suggestion(ending.release_id, at, history),
        )
        return replace(event, ending=replace(ending, fact=fact, suggestion=suggestion))

    async def _history(self) -> History | None:
        if self._history_dir is None:
            return None
        try:
            return await thread.to_thread(read, self._history_dir)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="history"))
            return History()

    async def _fact(
        self, release_id: int, side: str, at: datetime, history: History | None
    ) -> Fact | None:
        if self._fact_finder is None:
            return None
        try:
            return await self._fact_finder.find(release_id, side, at, history=history)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="fact"))
            return None

    async def _suggestion(
        self, release_id: int, at: datetime, history: History | None
    ) -> SuggestedRelease | None:
        if self._recommender is None:
            return None
        try:
            return await self._recommender.suggest(release_id, at, history=history)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="suggestion"))
            return None
