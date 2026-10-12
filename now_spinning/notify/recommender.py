from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from .. import journal, recommend, thread
from ..collection.collection import Collection
from ..collection.release import Release, by_id
from ..config import RecommendConfig
from ..history import CurrentPlay, History
from ..journal import entries


class Recommender(ABC):
    @abstractmethod
    async def suggest(
        self,
        after_release_id: int,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> recommend.Suggestion | None:
        """``after_release_id`` is the release whose side just finished, and
        ``history`` the listening history as already read by the caller.
        ``side_started_at`` places the side in its play, so a suggestion made
        after an earlier side of it holds nothing back. None
        where there is nothing to say. ``recommend.suggested`` is left to the
        caller, which journals it once the suggestion goes out."""


class HistoryRecommender(Recommender):
    def __init__(self, config: RecommendConfig, collection: Collection):
        self._config = config
        self._collection = collection

    async def suggest(
        self,
        after_release_id: int,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> recommend.Suggestion | None:
        current_play = history.current_play(after_release_id, side_started_at)
        # One read of the collection, so the record that just played is
        # looked up in the same releases the ranking runs over.
        releases = list(self._collection.releases)
        suggestion = await thread.to_thread(
            self._rank,
            releases,
            by_id(releases, after_release_id),
            at,
            history,
            current_play,
        )
        if suggestion is None:
            journal.write(entries.RecommendNothing())
        return suggestion

    def _rank(
        self,
        releases: list[Release],
        just_played_release: Release | None,
        at: datetime,
        history: History,
        current_play: CurrentPlay,
    ) -> recommend.Suggestion | None:
        suggestions = recommend.rank(
            releases,
            history,
            just_played_release=just_played_release,
            at=at,
            repeat_after=timedelta(days=self._config.min_repeat_interval_days),
            current_play=current_play,
        )
        return suggestions[0] if suggestions else None
