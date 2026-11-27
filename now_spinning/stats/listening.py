from __future__ import annotations

from datetime import tzinfo

from ..history import History
from .day_range import DayRange, local_day


def seconds_by_day(
    history: History, days: DayRange, zone: tzinfo | None
) -> list[float]:
    """Seconds listened on each of ``days``."""
    seconds = [0.0] * days.count
    for listen in days.listens(history, zone):
        day = local_day(listen.started_at, zone)
        seconds[(day - days.first_day).days] += listen.seconds
    return seconds
