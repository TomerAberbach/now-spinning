from __future__ import annotations

from collections.abc import Iterable
from datetime import tzinfo

from ..collection.release import Release
from ..history.lines import ListenLine
from .day_range import WEEK_DAYS, DayRange, local_day


def weekly_seconds(
    listens: Iterable[ListenLine],
    releases: Iterable[Release],
    days: DayRange,
    zone: tzinfo | None,
) -> dict[str, list[float]]:
    """Seconds listened to each genre a week, from the first of ``days``, which
    every listen began in. A record of several genres is shared among them."""
    genres_of = {
        release.discogs_id: release.genres for release in releases if release.genres
    }
    seconds: dict[str, list[float]] = {}
    for listen in listens:
        genres = genres_of.get(listen.release_id) if listen.release_id else None
        if not genres:
            continue
        week = (local_day(listen.started_at, zone) - days.first_day).days // WEEK_DAYS
        share = listen.seconds / len(genres)
        for genre in genres:
            seconds.setdefault(genre, [0.0] * days.weeks)[week] += share
    return seconds
