"""What a playback ending is worth, filled in on its way out.

A side ending is worth a fact, and a record ending a suggestion too. Both
are reads of the archive and the shelf, and both are included in the ending
itself rather than arriving as events of their own, so every sink has them
without one sink having to produce events for the others (see docs/facts.md
and docs/recommend.md).

The asking happens here, between the reporter and the sinks, rather than in
the reporter: it is a read of files and, for a fact, of a geocoder, and the
analysis loop must not wait on either. The dispatcher runs it on a task and
holds whatever follows behind it, so the sinks still hear the ending before
the needle drop that comes next.
"""

from __future__ import annotations

from collections.abc import Coroutine
from dataclasses import replace
from datetime import datetime
from typing import Any

from .. import journal
from ..journal import entries
from ..playback import Fact, PlaybackEnded, RecordEnded, SideEnded, Suggested
from .facts import FactFinder
from .recommend import Recommender
from .sinks import Enricher


class EndingEnricher(Enricher):
    """Fills in the fact and the suggestion an ending is worth.

    Which ending it is decides what is asked. A needle lifted mid-side ended
    no side, so nothing is asked: a fact is for a listener holding the
    record. A side that will be flipped is worth a fact, because the side
    ahead is most of what there is to say. Only a finished record is worth a
    suggestion, since a side A about to be flipped is not a record
    finishing. An ending with nobody to ask is declined, so the dispatcher
    spawns no task to fill in nothing.
    """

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
        """A lookup that fails costs the ending its fact or its suggestion and
        nothing else: the ending still goes out, bare, rather than the
        failure taking the events behind it down with it.
        """
        ending = event.ending
        assert isinstance(ending, SideEnded)
        fact = await self._fact(ending.release_id, ending.side, event.occurred_at)
        return replace(event, ending=replace(ending, fact=fact))

    async def _record_ended(self, event: PlaybackEnded) -> PlaybackEnded:
        ending = event.ending
        assert isinstance(ending, RecordEnded)
        at = event.occurred_at
        fact = await self._fact(ending.release_id, ending.side, at)
        play_next = await self._suggestion(ending.release_id, at)
        return replace(event, ending=replace(ending, fact=fact, play_next=play_next))

    async def _fact(self, release_id: int, side: str, at: datetime) -> Fact | None:
        if self._fact_finder is None:
            return None
        try:
            return await self._fact_finder.find(release_id, side, at)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="fact"))
            return None

    async def _suggestion(self, release_id: int, at: datetime) -> Suggested | None:
        if self._recommender is None:
            return None
        try:
            return await self._recommender.suggest(release_id, at)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="suggestion"))
            return None
