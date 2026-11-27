from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo

from ..collection.release import Release
from ..history import History
from .day_range import DayRange


@dataclass(frozen=True)
class PlayedRelease:
    release: Release
    plays: tuple[datetime, ...]
    """Oldest first, and empty for a release not played in the range."""


def plays_of(
    history: History, releases: Iterable[Release], days: DayRange, zone: tzinfo | None
) -> list[PlayedRelease]:
    """Each release's plays in ``days``, in the order of ``releases``."""
    return [
        PlayedRelease(release, _plays_in(history, release.discogs_id, days, zone))
        for release in releases
    ]


def _plays_in(
    history: History, release_id: int, days: DayRange, zone: tzinfo | None
) -> tuple[datetime, ...]:
    release_plays = history.plays.get(release_id)
    if release_plays is None:
        return ()
    return tuple(at for at in release_plays.at if days.contains(at, zone))


def recently_played(
    history: History, releases: Iterable[Release], *, count: int
) -> list[Release]:
    """The records played most recently, the latest first, as the collection
    has them."""
    by_id = {release.discogs_id: release for release in releases}
    newest_first = sorted(
        history.plays,
        key=lambda release_id: history.plays[release_id].last_at,
        reverse=True,
    )
    return [by_id[release_id] for release_id in newest_first if release_id in by_id][
        :count
    ]
