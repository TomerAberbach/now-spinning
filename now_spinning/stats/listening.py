from __future__ import annotations

from collections.abc import Iterable
from datetime import tzinfo

from ..history.lines import ListenLine
from .day_range import DayRange, local_day


def seconds_by_day(
    listens: Iterable[ListenLine], days: DayRange, zone: tzinfo | None
) -> list[float]:
    """Seconds listened on each of ``days``, which every listen began in."""
    seconds = [0.0] * days.count
    for listen in listens:
        day = local_day(listen.started_at, zone)
        seconds[(day - days.first_day).days] += listen.seconds
    return seconds
