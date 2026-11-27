from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta, tzinfo

from ..history import History
from ..history.lines import ListenLine
from .day_range import DayRange


def seconds_by_minute(
    history: History, days: DayRange, zone: tzinfo | None
) -> list[float]:
    """Seconds listened in each minute of the day, from midnight, a listen split
    across the minutes it ran through."""
    by_minute = [0.0] * _MINUTES_A_DAY
    for listen in days.listens(history, zone):
        for minute, seconds in _minutes_of(listen, zone):
            by_minute[minute] += seconds
    return by_minute


def seconds_by_hour(by_minute: list[float]) -> list[float]:
    return [sum(by_minute[hour * 60 : (hour + 1) * 60]) for hour in range(HOURS)]


HOURS = 24
_MINUTES_A_DAY = HOURS * 60


def _minutes_of(listen: ListenLine, zone: tzinfo | None) -> Iterator[tuple[int, float]]:
    """The local minutes of the day a listen ran through, with the seconds of
    it in each."""
    at, ends_at = listen.started_at, listen.ends_at
    while at < ends_at:
        local = at.astimezone(zone)
        # Stepped on the absolute clock, since local arithmetic across a fall
        # back lands in the first of the repeated hours, behind ``at``.
        into_minute = timedelta(seconds=local.second, microseconds=local.microsecond)
        until = min(ends_at, at - into_minute + timedelta(minutes=1))
        yield local.hour * 60 + local.minute, (until - at).total_seconds()
        at = until


def likeliest_minute(by_minute: list[float], hour: int) -> int:
    """The minute of ``hour``, from midnight, a record was playing at most
    often, each minute taken with the minutes around it, so one long sitting
    does not set it alone."""
    reach = _SMOOTHING_MINUTES // 2
    return max(
        range(hour * 60, (hour + 1) * 60),
        key=lambda minute: sum(
            by_minute[(minute + offset) % _MINUTES_A_DAY]
            for offset in range(-reach, reach + 1)
        ),
    )


_SMOOTHING_MINUTES = 11
