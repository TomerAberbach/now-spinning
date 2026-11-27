from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import tzinfo

from ..collection.release import Release
from ..history import History
from .day_range import DayRange


def seconds_by_year(
    history: History, releases: Iterable[Release], days: DayRange, zone: tzinfo | None
) -> dict[int, float]:
    """Seconds listened by the year each record first came out. A record with
    no year is left out."""
    years = {
        release.discogs_id: release.original_year
        for release in releases
        if release.original_year is not None
    }
    seconds: defaultdict[int, float] = defaultdict(float)
    for listen in days.listens(history, zone):
        year = years.get(listen.release_id) if listen.release_id else None
        if year is not None:
            seconds[year] += listen.seconds
    return dict(seconds)


def seconds_by_decade(by_year: Mapping[int, float]) -> dict[int, float]:
    """Keyed by the decade's first year."""
    by_decade: defaultdict[int, float] = defaultdict(float)
    for year, year_seconds in by_year.items():
        by_decade[year // 10 * 10] += year_seconds
    return dict(by_decade)
