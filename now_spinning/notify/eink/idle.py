"""The idle rotation: what the panel shows between records, built from the
listening history."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from enum import StrEnum

from ...clock import utc_now
from ...collection.collection import Collection
from ...collection.places import Place
from ...collection.release import Release, VinylFormat
from ...history import History, HistoryReader
from ...history.lines import ListenLine, PlaybackLine
from ...thread import to_thread
from .cities import city_as_far
from .groove import groove_traced
from .screen import (
    BlankScreen,
    DistanceScreen,
    Drawable,
    ListeningScreen,
    is_end_of_record,
    is_idle,
)


class IdleSlot(StrEnum):
    LISTENING = "listening"
    DISTANCE = "distance"


ROTATION = (IdleSlot.LISTENING, IdleSlot.DISTANCE)


def slots_after(showing: Drawable | None) -> tuple[IdleSlot, ...]:
    """The slots to try for the screen after ``showing``, in order. An idle
    screen's own slot comes last, so a rotation with nothing else to show
    draws it afresh."""
    match showing:
        case ListeningScreen():
            slot = IdleSlot.LISTENING
        case DistanceScreen():
            slot = IdleSlot.DISTANCE
        case _:
            return ROTATION
    at = ROTATION.index(slot)
    return ROTATION[at + 1 :] + ROTATION[: at + 1]


class IdleScreens:
    """Builds the rotation's screens, on a thread, because building one reads
    the disk."""

    def __init__(
        self,
        *,
        history_reader: HistoryReader | None = None,
        collection: Collection | None = None,
        home: Place | None = None,
        wall_clock: Callable[[], datetime] = utc_now,
        zone: tzinfo | None = None,
    ):
        """``collection`` gives each side its size and speed, and ``home``
        what the distance is compared with."""
        self._history_reader = history_reader
        self._collection = collection
        self._home = home
        self._wall_clock = wall_clock
        self._zone = zone

    @property
    def rotates(self) -> bool:
        """Whether there is a history to build the rotation from."""
        return self._history_reader is not None

    async def next_screen(self, showing: Drawable | None) -> Drawable:
        """Where no slot has anything to show, an end of record is drawn again
        and anything else gives way to a blank. The collection is read on the
        loop, because it builds the view it answers with as it is read, and
        the rest on a thread."""
        releases = () if self._collection is None else self._collection.releases
        return await to_thread(self._next_screen, showing, releases)

    def _next_screen(
        self, showing: Drawable | None, releases: Sequence[Release]
    ) -> Drawable:
        for slot in slots_after(showing):
            if (screen := self._screen(slot, releases)) is not None:
                return screen
        if showing is not None and (is_end_of_record(showing) or is_idle(showing)):
            return showing
        return BlankScreen()

    def night_left(self, *, start_hour: int, end_hour: int) -> timedelta | None:
        """How long the night now falls in has left to run, on the rotation's
        own clock, or None outside it."""
        return night_left(
            self._wall_clock(), self._zone, start_hour=start_hour, end_hour=end_hour
        )

    def _screen(self, slot: IdleSlot, releases: Sequence[Release]) -> Drawable | None:
        match slot:
            case IdleSlot.LISTENING:
                return self._listening()
            case IdleSlot.DISTANCE:
                return self._distance(releases)

    def _listening(self) -> ListeningScreen | None:
        if self._history_reader is None:
            return None
        return listening_screen(
            self._history_reader.read(), self._wall_clock(), self._zone
        )

    def _distance(self, releases: Sequence[Release]) -> DistanceScreen | None:
        if self._history_reader is None:
            return None
        return distance_screen(
            self._history_reader.read(),
            releases,
            self._home,
            self._wall_clock(),
            self._zone,
        )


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


def distance_screen(
    history: History,
    releases: Iterable[Release],
    home: Place | None,
    now: datetime,
    zone: tzinfo | None,
) -> DistanceScreen | None:
    """The groove traced since the history began, with a city as far from
    ``home`` where one is. None for a history with nothing in it."""
    if history.began_at is None:
        return None
    by_id = {release.discogs_id: release for release in releases}
    groove = groove_traced(
        history.playbacks, lambda playback: _format_of(playback, by_id)
    )
    began = history.began_at.astimezone(zone).date()
    window = f"since {_day(began, today=now.astimezone(zone).date())}"
    if not groove.turns:
        return DistanceScreen(heading=f"Nothing spun {window}", subheading=None)
    city = None if home is None else city_as_far(groove.miles, home)
    turns = f"{groove.turns:,} {_plural(groove.turns, 'turn')} of the platter"
    return DistanceScreen(
        heading=f"{_miles_text(groove.miles)} of groove {window}",
        subheading=(
            f"{turns}."
            if city is None
            else f"{turns}, far enough to reach {city.name}!"
        ),
    )


def _format_of(playback: PlaybackLine, by_id: dict[int, Release]) -> VinylFormat | None:
    release = by_id.get(playback.release_id) if playback.release_id else None
    if release is None or playback.side is None:
        return None
    return release.format_of(playback.side)


def _miles_text(miles: float) -> str:
    """A tenth of a mile while there are few."""
    rounded = round(miles, 1) if miles < 10 else round(miles)
    noun = "mile" if rounded == 1 else "miles"
    return f"{f'{rounded:,}'.removesuffix('.0')} {noun}"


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


def _day(day: date, *, today: date | None = None) -> str:
    """Month first, as a US date is written: October 14. A day in a year
    other than ``today``'s names its year."""
    if today is not None and day.year != today.year:
        return f"{day:%B} {day.day}, {day.year}"
    return f"{day:%B} {day.day}"


def _counted(count: int, noun: str) -> str:
    return f"{count} {_plural(count, noun)}"


def _plural(count: int, noun: str) -> str:
    return noun if count == 1 else f"{noun}s"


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
