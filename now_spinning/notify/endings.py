from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import journal, thread
from ..history import History, HistoryReader
from ..journal import entries
from ..playback import Fact, PlaybackEnded, RecordEnded, SideEnded, SuggestedRelease
from .fact_finder import FactFinder
from .recommender import Recommender
from .sinks import Enricher


class EndingEnricher(Enricher):
    """``history_dir`` is where the listening history is, read once per
    ending and handed to the finder and the recommender, or None where there
    is none."""

    def __init__(
        self,
        *,
        fact_finder: FactFinder | None = None,
        recommender: Recommender | None = None,
        history_dir: Path | None = None,
    ):
        self._fact_finder = fact_finder
        self._recommender = recommender
        self._history_reader = (
            None if history_dir is None else HistoryReader(history_dir)
        )

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded] | None:
        # An ending whose record is in doubt names the likeliest of two
        # pressings, and a fact or a suggestion about that one would be about
        # a record that may not have played.
        match event.ending:
            case SideEnded(settled=True) as ending if self._fact_finder is not None:
                return self._side_ended(event, ending)
            case RecordEnded(settled=True) as ending if (
                self._fact_finder is not None or self._recommender is not None
            ):
                return self._record_ended(event, ending)
            case _:
                return None

    async def _side_ended(
        self, event: PlaybackEnded, ending: SideEnded
    ) -> PlaybackEnded:
        history = await self._history()
        fact = await self._fact(event, ending, history)
        return replace(event, ending=replace(ending, fact=fact))

    async def _record_ended(
        self, event: PlaybackEnded, ending: RecordEnded
    ) -> PlaybackEnded:
        history = await self._history()
        fact, suggestion = await asyncio.gather(
            self._fact(event, ending, history),
            self._suggestion(ending.release_id, event.occurred_at, history),
        )
        return replace(event, ending=replace(ending, fact=fact, suggestion=suggestion))

    async def _history(self) -> History:
        """Raises where the history cannot be read, and the ending goes out
        as it is. Ranked against an empty one, a suggestion would ignore the
        repeat interval and a fact would miss the plays the history holds."""
        if self._history_reader is None:
            return History()
        return await thread.to_thread(self._history_reader.read)

    async def _fact(
        self, event: PlaybackEnded, ending: SideEnded | RecordEnded, history: History
    ) -> Fact | None:
        if self._fact_finder is None:
            return None
        try:
            return await self._fact_finder.find(
                ending.release_id,
                ending.side,
                event.occurred_at,
                history=history,
                side_started_at=event.started_at,
            )
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="fact"))
            return None

    async def _suggestion(
        self, release_id: int, at: datetime, history: History
    ) -> SuggestedRelease | None:
        if self._recommender is None:
            return None
        try:
            return await self._recommender.suggest(release_id, at, history=history)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="suggestion"))
            return None
