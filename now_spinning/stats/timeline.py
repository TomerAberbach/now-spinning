from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from ..history import History
from ..history.lines import ListenLine, SuggestionLine
from ..history.sides import assigned, of_one_record
from ..playback import ReleaseInfo
from .day_range import local_day


@dataclass(frozen=True)
class TimelineSide:
    started_at: datetime
    ended_at: datetime | None
    """None while the side plays, and where a stop cut its line off."""
    release_id: int | None
    release: ReleaseInfo | None
    """As the history names it. None where nothing identified it."""
    side: str | None
    listens: tuple[ListenLine, ...]
    """Oldest first."""
    ended_early: bool = False
    """The needle was lifted, or the process stopped, before the run-out."""
    fact: str | None = None
    """What the side was told at its end."""
    suggestion: SuggestionLine | None = None
    """What was suggested at its end."""


@dataclass(frozen=True)
class TimelineDay:
    day: date
    sides: tuple[TimelineSide, ...]
    """Newest first, each in the day it went on."""


def timeline(history: History, zone: tzinfo | None) -> list[TimelineDay]:
    """The days with a side on them, newest first."""
    by_day: dict[date, list[TimelineSide]] = {}
    for side in sorted(_sides(history), key=lambda side: side.started_at, reverse=True):
        by_day.setdefault(local_day(side.started_at, zone), []).append(side)
    return [TimelineDay(day, tuple(sides)) for day, sides in by_day.items()]


def _sides(history: History) -> Iterable[TimelineSide]:
    playbacks = sorted(history.playbacks, key=lambda playback: playback.started_at)
    on_playbacks, apart = assigned(playbacks, history.listens)
    # Each is stamped with the moment its side ended.
    facts: dict[tuple[int | None, datetime], str | None] = {
        (fact.release_id, fact.started_at): fact.text for fact in history.facts
    }
    suggestions = {
        (suggestion.after_release_id, suggestion.started_at): suggestion
        for suggestion in history.suggestions
    }
    for playback, listens in zip(playbacks, on_playbacks, strict=True):
        ending = (playback.release_id, playback.ends_at)
        yield TimelineSide(
            started_at=playback.started_at,
            ended_at=playback.ended_at,
            release_id=playback.release_id,
            release=playback.release,
            side=playback.side,
            listens=tuple(listens),
            ended_early=playback.ended_at is not None and not playback.ended_side,
            fact=facts.get(ending),
            suggestion=(
                None if playback.release_id is None else suggestions.get(ending)
            ),
        )
    yield from map(_unended, _joined(apart))


def _joined(listens: Iterable[ListenLine]) -> list[list[ListenLine]]:
    """The listens no playback holds, those of one side together. A playback's
    line is written when it ends."""
    sides: list[list[ListenLine]] = []
    for listen in listens:
        last = sides[-1][-1] if sides else None
        if (
            last is not None
            and of_one_record(_release_id(sides[-1]), listen.release_id)
            and listen.started_at - last.ends_at <= _LONGEST_GAP
        ):
            sides[-1].append(listen)
        else:
            sides.append([listen])
    return sides


_LONGEST_GAP = timedelta(minutes=1)
"""More than a gap between tracks, and less than turning a record over takes."""


def _release_id(listens: Iterable[ListenLine]) -> int | None:
    return next((one.release_id for one in listens if one.release_id is not None), None)


def _unended(listens: list[ListenLine]) -> TimelineSide:
    return TimelineSide(
        started_at=listens[0].started_at,
        ended_at=None,
        release_id=_release_id(listens),
        release=next((one.release for one in listens if one.release), None),
        side=None,
        listens=tuple(listens),
    )
