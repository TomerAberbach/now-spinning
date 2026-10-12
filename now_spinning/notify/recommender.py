from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from .. import journal, recommend, thread
from ..collection.collection import Collection
from ..collection.release import Release, by_id
from ..config import RecommendConfig
from ..history import History
from ..journal import entries
from ..playback import SuggestedRelease
from ..recommend import LastPlayed, Seen, Undated, Unseen


class Recommender(ABC):
    @abstractmethod
    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        """``after_release_id`` is the release that just finished, and
        ``history`` the listening history as already read by the caller. None
        where there is nothing to say."""


class HistoryRecommender(Recommender):
    def __init__(self, config: RecommendConfig, collection: Collection):
        self._config = config
        self._collection = collection

    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        # One read of the collection, so the record that just played is
        # looked up in the same releases the ranking runs over.
        releases = list(self._collection.releases)
        suggestion = await thread.to_thread(
            self._rank, releases, by_id(releases, after_release_id), at, history
        )
        if suggestion is None:
            journal.write(entries.RecommendNothing())
            return None
        release = suggestion.release
        day, observed = _last_played(suggestion.last_played)
        journal.write(
            entries.RecommendSuggested(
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
        return SuggestedRelease(
            release=release.info(),
            shared=suggestion.shared,
        )

    def _rank(
        self,
        releases: list[Release],
        just_played_release: Release | None,
        at: datetime,
        history: History,
    ) -> recommend.Suggestion | None:
        suggestions = recommend.rank(
            releases,
            history,
            just_played_release=just_played_release,
            at=at,
            repeat_after=timedelta(days=self._config.min_repeat_interval_days),
        )
        return suggestions[0] if suggestions else None


def _last_played(last_played: LastPlayed) -> tuple[str | None, bool]:
    match last_played:
        case Seen(at=at):
            return at.date().isoformat(), True
        case Unseen(since=since):
            return since.date().isoformat(), False
        case Undated():
            return None, False
