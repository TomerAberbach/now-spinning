from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from ..history import History
from ..history.lines import ListenLine, PlaybackLine


@dataclass(frozen=True)
class DayRange:
    first_day: date
    last_day: date
    """Included, like ``first_day``."""

    @property
    def count(self) -> int:
        return (self.last_day - self.first_day).days + 1

    @property
    def weeks(self) -> int:
        """Counted from the first day. The last may be cut short."""
        return (self.count - 1) // WEEK_DAYS + 1

    def contains(self, at: datetime, zone: tzinfo | None) -> bool:
        return self.first_day <= local_day(at, zone) <= self.last_day

    def listens(self, history: History, zone: tzinfo | None) -> Iterator[ListenLine]:
        """The listens that began in the range."""
        return (
            listen
            for listen in history.listens
            if self.contains(listen.started_at, zone)
        )

    def playbacks(
        self, history: History, zone: tzinfo | None
    ) -> Iterator[PlaybackLine]:
        """The playbacks that began in the range."""
        return (
            playback
            for playback in history.playbacks
            if self.contains(playback.started_at, zone)
        )


WEEK_DAYS = 7


def local_day(at: datetime, zone: tzinfo | None) -> date:
    return at.astimezone(zone).date()
