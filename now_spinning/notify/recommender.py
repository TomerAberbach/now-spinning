from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path

from .. import journal, recommend, thread
from ..collection.collection import Collection
from ..collection.release import Release, by_id
from ..config import RecommendConfig
from ..history import History
from ..history import suggestions as suggestion_lines
from ..journal import entries
from ..playback import ReleaseInfo, SuggestedRelease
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

    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        just_played_release = by_id(self._collection.releases, after_release_id)
        suggestion = await thread.to_thread(
            self._rank_and_record, just_played_release, at, history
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
            release=ReleaseInfo(
                discogs_id=release.discogs_id,
                artist=release.artist,
                title=release.title,
                cover_image=release.cover_image,
            ),
            shared=suggestion.shared,
        )

    def _rank_and_record(
        self, just_played_release: Release | None, at: datetime, history: History
    ) -> recommend.Suggestion | None:
        # The listener's clock. The day seeds the shuffle, so an evening of
        # sides is answered the same way and tomorrow afresh, and the hour is
        # compared with the hours the records played at. In UTC the day would
        # turn mid-evening west of Greenwich, and a daylight-saving change
        # would move every earlier play an hour.
        local_at = at.astimezone()
        suggestions = recommend.rank(
            self._collection.releases,
            history,
            just_played_release=just_played_release,
            seed=local_at.date().isoformat(),
            now=local_at,
            repeat_after=timedelta(days=self._config.min_repeat_interval_days),
        )
        if not suggestions:
            return None
        suggestion = suggestions[0]
        suggestion_lines.write(
            self._dir, suggestion.release, after_release=just_played_release, at=at
        )
        return suggestion


def _last_played(last_played: LastPlayed) -> tuple[str | None, bool]:
    match last_played:
        case Seen(at=at):
            return at.date().isoformat(), True
        case Unseen(since=since):
            return since.date().isoformat(), False
        case Undated():
            return None, False
