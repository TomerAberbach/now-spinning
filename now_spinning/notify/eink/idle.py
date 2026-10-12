"""The idle rotation: what the panel shows between records, built from the
listening history and the suggested record's cover."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, tzinfo
from enum import StrEnum
from pathlib import Path

from ...clock import utc_now
from ...collection.covers import Covers
from ...history import CurrentPlay, History, HistoryReader, LastSide
from ...history.lines import ListenLine, SuggestionLine
from ...playback import (
    PlaybackEnded,
    PlaybackEvent,
    RecordEnded,
    SideEnded,
    SuggestedRelease,
    TrackIdentified,
)
from .screen import (
    BlankScreen,
    CoverScreen,
    Drawable,
    ListeningScreen,
    is_end_of_record,
    is_idle,
    suggested_line,
)


class IdleSlot(StrEnum):
    LISTENING = "listening"
    COVER = "cover"


ROTATION = (IdleSlot.COVER, IdleSlot.LISTENING)
"""The suggestion's cover first, while what to put on next is still the question."""


def slots_after(showing: Drawable | None) -> tuple[IdleSlot, ...]:
    """The slots to try for the screen after ``showing``, in order. An idle
    screen's own slot comes last, so a rotation with nothing else to show
    draws it afresh. An end of record already names the suggestion, so its
    cover waits a turn."""
    if is_end_of_record(showing):
        return (IdleSlot.LISTENING, IdleSlot.COVER)
    match showing:
        case ListeningScreen():
            slot = IdleSlot.LISTENING
        case CoverScreen():
            slot = IdleSlot.COVER
        case _:
            return ROTATION
    at = ROTATION.index(slot)
    return ROTATION[at + 1 :] + ROTATION[: at + 1]


@dataclass(frozen=True)
class LastRecord:
    release_id: int
    suggestion: SuggestedRelease | None = None


@dataclass(frozen=True)
class IdleMemory:
    """What the rotation keeps of the playbacks before."""

    playing_id: int | None = None
    """The release a settled identification named in the playback under way."""
    last_record: LastRecord | None = None

    def after(self, event: PlaybackEvent) -> IdleMemory:
        match event:
            case TrackIdentified(now_playing=now_playing) if now_playing.settled:
                return replace(self, playing_id=now_playing.release.discogs_id)
            case PlaybackEnded(
                ending=SideEnded(release=release, suggestion=suggestion)
                | RecordEnded(release=release, suggestion=suggestion)
            ):
                return IdleMemory(
                    last_record=LastRecord(release.discogs_id, suggestion)
                )
            case PlaybackEnded():
                return IdleMemory(last_record=self._lifted())
            case _:
                return self

    def _lifted(self) -> LastRecord | None:
        """A suggestion follows the record it was made after, so it stands
        only where that record is the one lifted."""
        previous = self.last_record
        if self.playing_id is None or (
            previous is not None and previous.release_id == self.playing_id
        ):
            return previous
        return LastRecord(self.playing_id)


class IdleScreens:
    """Builds the rotation's screens. Reads the disk and the wall clock, so
    it runs off the loop."""

    def __init__(
        self,
        *,
        history_reader: HistoryReader | None = None,
        covers: Covers | None = None,
        wall_clock: Callable[[], datetime] = utc_now,
        zone: tzinfo | None = None,
    ):
        self._history_reader = history_reader
        self._covers = covers
        self._wall_clock = wall_clock
        self._zone = zone

    def next_screen(
        self, showing: Drawable | None, last_record: LastRecord | None
    ) -> Drawable:
        """Where no slot has anything to show, an end of record is drawn again
        and anything else gives way to a blank."""
        for slot in slots_after(showing):
            if (screen := self._screen(slot, last_record)) is not None:
                return screen
        if showing is not None and (is_end_of_record(showing) or is_idle(showing)):
            return showing
        return BlankScreen()

    def recalled(self) -> IdleMemory | None:
        """The last record the history holds, with the suggestion made after
        it, for a process that has seen no playback yet. None without a
        history to rotate through."""
        if self._history_reader is None:
            return None
        history = self._history_reader.read()
        last_side = history.last_side
        if last_side is None:
            return IdleMemory()
        suggestion = _suggested_after(history.suggestions, last_side)
        return IdleMemory(last_record=LastRecord(last_side.release_id, suggestion))

    def night_left(self, *, start_hour: int, end_hour: int) -> timedelta | None:
        """How long the night now falls in has left to run, on the rotation's
        own clock, or None outside it."""
        return night_left(
            self._wall_clock(), self._zone, start_hour=start_hour, end_hour=end_hour
        )

    async def fetch_cover(self, suggestion: SuggestedRelease) -> bool:
        """Keep the suggested record's cover for the cover screen. True where
        this call kept it. Raises where the cover's source could not answer."""
        if self._covers is None:
            return False
        return await self._covers.fetch(suggestion.release.discogs_id)

    async def aclose(self) -> None:
        if self._covers is not None:
            await self._covers.aclose()

    def _screen(
        self, slot: IdleSlot, last_record: LastRecord | None
    ) -> Drawable | None:
        match slot:
            case IdleSlot.LISTENING:
                return self._listening()
            case IdleSlot.COVER:
                return self._cover(last_record)

    def _listening(self) -> ListeningScreen | None:
        if self._history_reader is None:
            return None
        return listening_screen(
            self._history_reader.read(), self._wall_clock(), self._zone
        )

    def _cover(self, last_record: LastRecord | None) -> CoverScreen | None:
        suggestion = None if last_record is None else last_record.suggestion
        if self._covers is None or suggestion is None:
            return None
        path = self._covers.kept(suggestion.release.discogs_id)
        if path is None or not _opens(path):
            return None
        return CoverScreen(cover=path, suggestion_line=suggested_line(suggestion))


def _suggested_after(
    suggestion_lines: Iterable[SuggestionLine], last_side: LastSide
) -> SuggestedRelease | None:
    """The last suggestion made after the side, where its line names the
    release in full."""
    side = CurrentPlay(last_side.release_id, last_side.started_at)
    suggestion_line = max(
        (
            suggestion_line
            for suggestion_line in suggestion_lines
            if side.suggested(suggestion_line)
        ),
        key=lambda suggestion_line: suggestion_line.started_at,
        default=None,
    )
    if suggestion_line is None or suggestion_line.release is None:
        return None
    return SuggestedRelease(release=suggestion_line.release, shared=())


def _opens(path: Path) -> bool:
    """Decoded in full: a file cut short passes a check of its header, then
    fails the render every time the rotation reaches it."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError):
        return False
    return True


_WEEK_DAYS = 7


def listening_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ListeningScreen | None:
    """A year of weeks ending in the current one, or the weeks since the
    history began. A listen counts toward the day it began on. None for a
    history with nothing in it."""
    if history.began_at is None:
        return None
    today = now.astimezone(zone).date()
    year_ago = today - timedelta(days=WEEKS * _WEEK_DAYS + today.weekday())
    began = history.began_at.astimezone(zone).date()
    first_day = max(year_ago, began)
    minutes = _daily_minutes(history.listens, first_day, today, zone)
    window = "in the past year" if first_day == year_ago else f"since {_day(began)}"
    return ListeningScreen(
        heading=(
            f"{_hours_text(sum(minutes))} of spinning {window}"
            if any(minutes)
            else f"Nothing spun {window}"
        ),
        subheading=_busiest_text(first_day, minutes),
        first_day=first_day,
        minutes=minutes,
    )


WEEKS = 52
"""Before the current week, as a year of contributions is drawn."""


def _daily_minutes(
    listens: Iterable[ListenLine], first_day: date, last_day: date, zone: tzinfo | None
) -> tuple[int, ...]:
    """Minutes listened on each day from ``first_day`` through ``last_day``."""
    seconds = [0.0] * ((last_day - first_day).days + 1)
    for listen in listens:
        day = (listen.started_at.astimezone(zone).date() - first_day).days
        if 0 <= day < len(seconds):
            seconds[day] += (listen.ends_at - listen.started_at).total_seconds()
    return tuple(round(day_s / 60) for day_s in seconds)


def _hours_text(minutes: int) -> str:
    if minutes < 60:
        return _counted(minutes, "minute")
    return _counted(round(minutes / 60), "hour")


def _busiest_text(first_day: date, minutes: tuple[int, ...]) -> str | None:
    played_days = sum(1 for day_minutes in minutes if day_minutes)
    if not played_days:
        return None
    most = max(minutes)
    busiest = first_day + timedelta(days=minutes.index(most))
    return (
        f"{_counted(played_days, 'day')} with a record on. "
        f"The busiest was {_day(busiest)} with {_length_text(most)}."
    )


def _length_text(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _day(day: date) -> str:
    """Month first, as a US date is written: October 14."""
    return f"{day:%B} {day.day}"


def _counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def night_left(
    at: datetime, zone: tzinfo | None, *, start_hour: int, end_hour: int
) -> timedelta | None:
    """How long the night ``at`` falls in has left to run, or None outside
    it. A start after the end is a night across midnight."""
    local = at.astimezone(zone)
    hour = local.hour
    if not _in_night(hour, start_hour, end_hour):
        return None
    end_day = local.date() if hour < end_hour else local.date() + timedelta(days=1)
    ends = _at_local(datetime.combine(end_day, time(end_hour)), zone)
    # Subtracted as instants, so a clock change inside the night counts.
    return ends - at


def _in_night(hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return start_hour != end_hour and (hour >= start_hour or hour < end_hour)


def _at_local(wall_time: datetime, zone: tzinfo | None) -> datetime:
    """The instant ``wall_time`` reads on the clock in ``zone``, by the offset
    in force then. None reads it by the system's rules."""
    return wall_time.astimezone() if zone is None else wall_time.replace(tzinfo=zone)
