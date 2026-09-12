"""Deciding what to put on next, when a record finishes.

Not a sink: what it produces is carried by the ending itself, so every sink
receives it without one sink having to make events for the others. The
reporter asks, once, on the ending that finished a record (see
docs/recommend.md).

The ranking is :mod:`now_spinning.recommend`, which reads nothing and
decides everything. What is here is the reading and the writing around it:
the shelf from the collection, the history from disk, and the line the
suggestion leaves behind.

The reading, the ranking and the writing happen on one thread, because each
is a file the loop must not wait on and splitting them would cost three
hops to save nothing. The loop waits out that one hop, which is the moment
after a record finished and nothing is playing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path

from .. import history, journal, recommend, thread
from ..collection.collection import Collection
from ..collection.release import Release
from ..config import RecommendConfig
from ..history import suggestions
from ..journal import entries
from ..playback import ReleaseInfo, Suggested


class Recommender(ABC):
    """Whatever answers "what now" when a record has finished."""

    @abstractmethod
    async def suggest(self, after: int | None, at: datetime) -> Suggested | None:
        """A record to put on next, or None where there is nothing to say.

        ``after`` is the release that just finished, or None where nothing
        identified it, which is a record with nothing to be like rather than
        a reason to say nothing.
        """
        ...


class HistoryRecommender(Recommender):
    """Ranks the shelf against the listening history, and writes it down."""

    def __init__(
        self,
        config: RecommendConfig,
        collection: Collection,
        *,
        history_dir: Path,
    ):
        self._config = config
        self._collection = collection
        self._dir = history_dir

    async def suggest(self, after: int | None, at: datetime) -> Suggested | None:
        played = self._release(after)
        suggestion = await thread.to_thread(self._rank_and_record, played, at)
        if suggestion is None:
            journal.write(entries.NothingToSuggest())
            return None
        release = suggestion.release
        journal.write(
            entries.RecordSuggested(
                artist=release.artist,
                title=release.title,
                release_id=release.discogs_id,
                affinity=round(suggestion.affinity, 2),
                shared=suggestion.shared,
                last_played=(
                    None
                    if suggestion.last_played is None
                    else suggestion.last_played.date().isoformat()
                ),
                observed=suggestion.observed,
                held_back=suggestion.held_back,
            )
        )
        return Suggested(
            release=ReleaseInfo(
                discogs_id=release.discogs_id,
                artist=release.artist,
                title=release.title,
                cover_image=release.cover_image,
            ),
            shared=suggestion.shared,
        )

    def _rank_and_record(
        self, played: Release | None, at: datetime
    ) -> recommend.Suggestion | None:
        """Read the history, rank the shelf against it, write down the answer.

        The day is what seeds the order among records nothing else
        separates, so an evening of flipping sides is answered consistently
        and tomorrow is answered afresh.
        """
        ranked = recommend.rank(
            self._collection.releases,
            history.read(self._dir),
            just_played=played,
            seed=at.date().isoformat(),
            now=at,
            repeat_after=timedelta(days=self._config.min_repeat_interval_days),
        )
        if not ranked:
            return None
        suggestion = ranked[0]
        suggestions.write(self._dir, suggestion.release, after=played, at=at)
        return suggestion

    def _release(self, release_id: int | None) -> Release | None:
        if release_id is None:
            return None
        return next(
            (r for r in self._collection.releases if r.discogs_id == release_id), None
        )
