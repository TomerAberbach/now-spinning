from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import replace
from typing import Any

from .. import journal, suggest, thread
from ..history import History, HistoryReader, ToldFacts
from ..journal import entries
from ..playback import Fact, PlaybackEnded, RecordEnded, SideEnded, SuggestedRelease
from ..suggest import LastPlayed, PlayedInWindow, Undated, UnplayedInWindow
from .fact_finder import FactFinder
from .sinks import Enricher
from .suggester import Suggester


class EndingEnricher(Enricher):
    """Reads the listening history once per ending and hands it to the finder
    and the suggester. What the ending goes out with is journaled after
    every answer is in, so an ending the deadline cancels journals no fact
    or suggestion."""

    def __init__(
        self,
        history_reader: HistoryReader,
        *,
        fact_finder: FactFinder | None = None,
        suggester: Suggester | None = None,
    ):
        self._history_reader = history_reader
        self._fact_finder = fact_finder
        self._suggester = suggester

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded] | None:
        # An ending whose record is in doubt names the likeliest of two
        # pressings, and a fact or a suggestion about that one would be about
        # a record that may not have played.
        match event.ending:
            case (SideEnded(settled=True) | RecordEnded(settled=True)) as ending:
                return self._ended(event, ending)
            case _:
                return None

    async def _ended(
        self, event: PlaybackEnded, ending: SideEnded | RecordEnded
    ) -> PlaybackEnded:
        history = await self._history()
        ranked_facts, suggestion = await asyncio.gather(
            self._facts(event, ending, history),
            self._suggestion(event, ending, history),
        )
        return replace(
            event,
            ending=replace(
                ending,
                fact=_told_fact(
                    ranked_facts, history.told_facts, ending.release.discogs_id
                ),
                suggestion=_suggested_release(suggestion),
            ),
        )

    async def _history(self) -> History:
        """Raises where the history cannot be read, and the ending goes out
        as it is. Ranked against an empty one, a suggestion would ignore the
        repeat interval and a fact would miss the plays the history holds."""
        return await thread.to_thread(self._history_reader.read)

    async def _facts(
        self, event: PlaybackEnded, ending: SideEnded | RecordEnded, history: History
    ) -> list[Fact]:
        if self._fact_finder is None:
            return []
        try:
            return await self._fact_finder.find(
                ending.release.discogs_id,
                ending.side,
                event.occurred_at,
                history=history,
                side_started_at=event.started_at,
            )
        except Exception as error:
            journal.write(entries.OffloadFailed.of(error, task="fact"))
            return []

    async def _suggestion(
        self, event: PlaybackEnded, ending: SideEnded | RecordEnded, history: History
    ) -> suggest.Suggestion | None:
        if self._suggester is None:
            return None
        try:
            return await self._suggester.suggest(
                ending.release.discogs_id,
                event.occurred_at,
                history=history,
                side_started_at=event.started_at,
            )
        except Exception as error:
            journal.write(entries.OffloadFailed.of(error, task="suggestion"))
            return None


def _told_fact(
    ranked_facts: list[Fact], told_facts: ToldFacts, release_id: int
) -> Fact | None:
    """Journals the likeliest fact as told, with the ones it beat and when it
    was last told about the record."""
    if not ranked_facts:
        return None
    fact, *passed_over = ranked_facts
    last_told = told_facts.shape_told(release_id, fact.shape)
    journal.write(
        entries.FactsTold(
            text=fact.text,
            shape=fact.shape,
            group=fact.group,
            last_told=None if last_told is None else last_told.isoformat(),
            passed_over=[
                {"shape": passed.shape, "group": passed.group} for passed in passed_over
            ],
        )
    )
    return fact


def _suggested_release(
    suggestion: suggest.Suggestion | None,
) -> SuggestedRelease | None:
    """Journals the suggestion with what decided it."""
    if suggestion is None:
        return None
    release = suggestion.release
    day, observed = _last_played(suggestion.last_played)
    journal.write(
        entries.SuggestSuggested(
            artist=release.artist,
            title=release.title,
            release_id=release.discogs_id,
            affinity=round(suggestion.affinity, 2),
            shared=suggestion.shared,
            last_played=day,
            observed=observed,
            held_back=suggestion.held_back,
        )
    )
    return SuggestedRelease(release=release.info(), shared=suggestion.shared)


def _last_played(last_played: LastPlayed) -> tuple[str | None, bool]:
    match last_played:
        case PlayedInWindow(at=at):
            return at.date().isoformat(), True
        case UnplayedInWindow(since=since):
            return since.date().isoformat(), False
        case Undated():
            return None, False
