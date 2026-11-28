from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from ..history import History
from ..history.lines import ListenLine, PlaybackLine, SuggestionLine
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
    starts = [playback.started_at for playback in playbacks]
    on_playback: dict[int, list[ListenLine]] = {}
    apart: list[ListenLine] = []
    for listen in sorted(history.listens, key=lambda listen: listen.started_at):
        at = _heard_on(listen, playbacks, starts)
        (apart if at is None else on_playback.setdefault(at, [])).append(listen)
    # Each is stamped with the moment its side ended.
    facts: dict[tuple[int | None, datetime], str | None] = {
        (fact.release_id, fact.started_at): fact.text for fact in history.facts
    }
    suggestions = {
        (suggestion.after_release_id, suggestion.started_at): suggestion
        for suggestion in history.suggestions
    }
    for at, playback in enumerate(playbacks):
        ending = (playback.release_id, playback.ends_at)
        yield TimelineSide(
            started_at=playback.started_at,
            ended_at=playback.ended_at,
            release_id=playback.release_id,
            release=playback.release,
            side=playback.side,
            listens=tuple(on_playback.get(at, ())),
            ended_early=playback.ended_at is not None and not playback.ended_side,
            fact=facts.get(ending),
            suggestion=(
                None if playback.release_id is None else suggestions.get(ending)
            ),
        )
    yield from map(_unended, _joined(apart))


def _heard_on(
    listen: ListenLine, playbacks: Sequence[PlaybackLine], starts: Sequence[datetime]
) -> int | None:
    """Which playback the listen overlaps most. A fingerprint can date a track
    dropped into partway from before the needle drop, or from inside the side
    before."""
    after = bisect_right(starts, listen.ends_at)
    overlaps = {
        at: min(listen.ends_at, playbacks[at].ends_at)
        - max(listen.started_at, playbacks[at].started_at)
        for at in range(max(0, after - _SIDES_A_LISTEN_REACHES), after)
        if _of_one_record(playbacks[at].release_id, listen.release_id)
    }
    most = max(overlaps, key=overlaps.__getitem__, default=None)
    if most is None or overlaps[most] < timedelta(0):
        return None
    return most


_SIDES_A_LISTEN_REACHES = 3
"""Back from its end, past a needle lifted and dropped again within the track."""


def _of_one_record(release_id: int | None, other_id: int | None) -> bool:
    """Whether the two can be of one record, which an unidentified one can."""
    return release_id is None or other_id is None or release_id == other_id


def _joined(listens: Iterable[ListenLine]) -> list[list[ListenLine]]:
    """The listens no playback holds, those of one side together. A playback's
    line is written when it ends."""
    sides: list[list[ListenLine]] = []
    for listen in listens:
        last = sides[-1][-1] if sides else None
        if (
            last is not None
            and _of_one_record(_release_id(sides[-1]), listen.release_id)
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
