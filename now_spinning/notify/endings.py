from __future__ import annotations

from collections.abc import Coroutine
from dataclasses import replace
from datetime import datetime
from typing import Any

from .. import journal
from ..journal import entries
from ..playback import Fact, PlaybackEnded, RecordEnded, SideEnded, SuggestedRelease
from .fact_finder import FactFinder
from .recommender import Recommender
from .sinks import Enricher


class EndingEnricher(Enricher):
    def __init__(
        self,
        *,
        fact_finder: FactFinder | None = None,
        recommender: Recommender | None = None,
    ):
        self._fact_finder = fact_finder
        self._recommender = recommender

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded] | None:
        match event.ending:
            case SideEnded() if self._fact_finder is not None:
                return self._side_ended(event)
            case RecordEnded() if (
                self._fact_finder is not None or self._recommender is not None
            ):
                return self._record_ended(event)
            case _:
                return None

    async def _side_ended(self, event: PlaybackEnded) -> PlaybackEnded:
        ending = event.ending
        assert isinstance(ending, SideEnded)
        fact = await self._fact(ending.release_id, ending.side, event.occurred_at)
        return replace(event, ending=replace(ending, fact=fact))

    async def _record_ended(self, event: PlaybackEnded) -> PlaybackEnded:
        ending = event.ending
        assert isinstance(ending, RecordEnded)
        at = event.occurred_at
        fact = await self._fact(ending.release_id, ending.side, at)
        suggestion = await self._suggestion(ending.release_id, at)
        return replace(event, ending=replace(ending, fact=fact, suggestion=suggestion))

    async def _fact(self, release_id: int, side: str, at: datetime) -> Fact | None:
        if self._fact_finder is None:
            return None
        try:
            return await self._fact_finder.find(release_id, side, at)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="fact"))
            return None

    async def _suggestion(
        self, release_id: int, at: datetime
    ) -> SuggestedRelease | None:
        if self._recommender is None:
            return None
        try:
            return await self._recommender.suggest(release_id, at)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="suggestion"))
            return None
