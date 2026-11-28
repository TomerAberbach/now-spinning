"""The idle rotation: what the panel shows between records, built from the
listening history."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import NamedTuple

from ...clock import utc_now
from ...collection.collection import Collection
from ...collection.places import Places
from ...collection.release import (
    Company,
    Release,
)
from ...history import History, HistoryReader
from ...idle_slot import IdleSlot, slots_from
from ...place import Place
from ...stats.clock import HOURS, likeliest_minute, seconds_by_hour, seconds_by_minute
from ...stats.credits import in_order_of_release, shared_credits
from ...stats.day_range import WEEK_DAYS, DayRange
from ...stats.decades import seconds_by_decade, seconds_by_year
from ...stats.genres import weekly_seconds
from ...stats.groove import groove_traced
from ...stats.listening import seconds_by_day
from ...stats.origins import making_companies, origins_of
from ...stats.plays import plays_of, recently_played
from ...stats.trace import Traced, traced
from ...thread import to_thread
from ...units import Units
from .cities import city_as_far
from .screen import (
    Arc,
    BlankScreen,
    ClockScreen,
    CollectionScreen,
    ConnectionsScreen,
    DecadeBar,
    DecadesScreen,
    DistanceScreen,
    Drawable,
    GenreBand,
    GenresScreen,
    IdleDrawable,
    ListeningScreen,
    MostPlayedRow,
    MostPlayedScreen,
    OriginsScreen,
    TraceScreen,
    is_end_of_record,
    is_idle,
    slot_of,
)


class IdleScreens:
    """Builds the rotation's screens. The history is read and the screens are
    built on a thread, and the collection is read on the loop. A company not
    yet placed is looked up on a task of its own, so a screen is built from
    the places already known and the lookups show at the next move."""

    def __init__(
        self,
        *,
        history_reader: HistoryReader | None = None,
        collection: Collection | None = None,
        places: Places | None = None,
        home: Place | None = None,
        units: Units = Units.IMPERIAL,
        journal_dir: Path | None = None,
        wall_clock: Callable[[], datetime] = utc_now,
        zone: tzinfo | None = None,
    ):
        """``collection`` gives each side its size and speed and each record
        the companies that made it, ``places`` places the companies, and
        ``home`` is what the distance is compared with and is marked on the
        map of where a record was made. ``units`` writes the distance.
        ``journal_dir`` holds the journals whose level trace the last record's
        tracks are drawn from."""
        self._history_reader = history_reader
        self._collection = collection
        self._places = places
        self._home = home
        self._units = units
        self._journal_dir = journal_dir
        self._lookups: asyncio.Task[object] | None = None
        self._wall_clock = wall_clock
        self._zone = zone

    @property
    def rotates(self) -> bool:
        """Whether there is a history to build the rotation from."""
        return self._history_reader is not None

    def now(self) -> datetime:
        return self._wall_clock()

    async def next_screen(
        self,
        showing: Drawable | None,
        first: IdleSlot,
        *,
        without: Container[IdleSlot] = (),
    ) -> Drawable:
        """The slots but those in ``without`` are tried in rotation order from
        ``first``, passing over a screen too sparse to read. Where no slot has
        a screen left, an end of record is painted again and anything else
        gives way to a blank.

        Raises :class:`UndrawableScreen` for the first slot whose screen
        cannot be built."""
        screen = await self._first_of(
            (slot for slot in slots_from(first) if slot not in without),
            lambda screen: not is_sparse(screen),
        )
        if screen is not None:
            return screen
        if showing is not None and (
            is_end_of_record(showing)
            or (
                is_idle(showing)
                and not is_sparse(showing)
                and slot_of(showing) not in without
            )
        ):
            return showing
        return BlankScreen()

    async def screen_of(self, slot: IdleSlot) -> IdleDrawable | None:
        """``slot``'s screen, however sparse, or None where it has nothing to
        show. Raises :class:`UndrawableScreen` where it cannot be built."""
        return await self._first_of((slot,), lambda _: True)

    async def _first_of(
        self, slots: Iterable[IdleSlot], accepts: Callable[[IdleDrawable], bool]
    ) -> IdleDrawable | None:
        if self._history_reader is None:
            return None
        # Read on the loop, because the collection builds the view it answers
        # with as it is read.
        releases = () if self._collection is None else self._collection.releases
        history = await to_thread(self._history_reader.read)
        now = self._wall_clock()
        for slot in slots:
            try:
                screen = await self._screen(slot, history, releases, now)
            except Exception as error:
                raise UndrawableScreen(slot, error) from error
            if screen is not None and accepts(screen):
                return screen
        return None

    def night_left(self, *, start_hour: int, end_hour: int) -> timedelta | None:
        """How long the night now falls in has left to run, on the rotation's
        own clock, or None outside it."""
        return night_left(
            self._wall_clock(), self._zone, start_hour=start_hour, end_hour=end_hour
        )

    async def _screen(
        self,
        slot: IdleSlot,
        history: History,
        releases: Sequence[Release],
        now: datetime,
    ) -> IdleDrawable | None:
        match slot:
            case IdleSlot.LISTENING:
                return await to_thread(listening_screen, history, now, self._zone)
            case IdleSlot.DISTANCE:
                return await to_thread(
                    distance_screen,
                    history,
                    releases,
                    self._home,
                    now,
                    self._zone,
                    units=self._units,
                )
            case IdleSlot.TRACE:
                if self._journal_dir is None:
                    return None
                return await to_thread(trace_screen, self._journal_dir)
            case IdleSlot.CLOCK:
                return await to_thread(clock_screen, history, now, self._zone)
            case IdleSlot.DECADES:
                return await to_thread(
                    decades_screen, history, releases, now, self._zone
                )
            case IdleSlot.CONNECTIONS:
                return await to_thread(connections_screen, releases)
            case IdleSlot.COLLECTION:
                return await to_thread(
                    collection_screen, history, releases, now, self._zone
                )
            case IdleSlot.GENRES:
                return await to_thread(
                    genres_screen, history, releases, now, self._zone
                )
            case IdleSlot.MOST_PLAYED:
                return await to_thread(
                    most_played_screen, history, releases, now, self._zone
                )
            case IdleSlot.ORIGINS:
                return await self._origins(history, releases)

    async def _origins(
        self, history: History, releases: Sequence[Release]
    ) -> OriginsScreen | None:
        """The most recently played record with a place known for a stage of
        its making. Every company the recent records name is looked up in the
        meantime."""
        places = self._places
        if places is None:
            return None
        recent = await to_thread(
            recently_played, history, releases, count=_RECENT_RECORDS
        )
        self._look_up(
            places,
            (company for release in recent for company in making_companies(release)),
        )
        for release in recent:
            known = places.known(making_companies(release))
            if (screen := origins_screen(release, known, self._home)) is not None:
                return screen
        return None

    def _look_up(self, places: Places, companies: Iterable[Company]) -> None:
        """Once at a time, and for as long as the lookups take, because
        nothing waits on them. The locator skips a company already asked
        about."""
        if self._lookups is not None and not self._lookups.done():
            return
        self._lookups = asyncio.create_task(
            places.places(list(companies), bounded=False), name="idle-places"
        )

    async def aclose(self) -> None:
        if (lookups := self._lookups) is not None:
            lookups.cancel()
            await asyncio.gather(lookups, return_exceptions=True)


class UndrawableScreen(Exception):
    """The screen of one slot cannot be built or rendered, whatever the panel
    does."""

    def __init__(self, slot: IdleSlot, error: Exception):
        super().__init__(f"{slot} screen: {error!r}")
        self.slot = slot
        self.error = error


def is_sparse(screen: IdleDrawable) -> bool:
    """Whether the screen draws fewer than ``MIN_ITEMS`` items of data. An item
    that is drawn empty is not counted."""
    items = _items(screen)
    return items is not None and items < MIN_ITEMS


MIN_ITEMS = 4


def _items(screen: IdleDrawable) -> int | None:
    """None for a screen shown however little it holds."""
    match screen:
        case ListeningScreen(minutes=minutes) | ClockScreen(minutes=minutes):
            return _filled(minutes)
        case TraceScreen(lines=lines):
            return _filled(lines)
        case DecadesScreen(bars=bars):
            return _filled(bar.minutes for bar in bars)
        case ConnectionsScreen(arcs=arcs):
            return len(arcs)
        case CollectionScreen(plays=plays):
            return _filled(plays)
        case GenresScreen(bands=bands):
            return _filled(any(band.minutes) for band in bands)
        case MostPlayedScreen(rows=rows):
            return len(rows)
        case DistanceScreen() | OriginsScreen():
            # A distance is one number, and most records credit few companies.
            return None


def _filled(items: Iterable[object]) -> int:
    return sum(1 for item in items if item)


def listening_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ListeningScreen | None:
    """A year of weeks ending in the current one, or the weeks since the
    history began. A listen counts toward the day it began on. None for a
    history with nothing in it."""
    year = _year_window(history, now, zone)
    if year is None:
        return None
    first_day = year.days.first_day
    minutes = tuple(
        round(day_s / 60)
        for day_s in seconds_by_day(year.days.listens(history, zone), year.days, zone)
    )
    return ListeningScreen(
        heading=(
            f"{_hours_text(sum(minutes))} of spinning {year.text}"
            if any(minutes)
            else f"Nothing spun {year.text}"
        ),
        subheading=_busiest_text(first_day, minutes),
        first_day=first_day,
        minutes=minutes,
    )


WEEKS = 52
"""Before the current week, as a year of contributions is drawn."""


class _NamedRange(NamedTuple):
    days: DayRange
    text: str
    """As a heading ends: "in the past year"."""


def _year_window(
    history: History, now: datetime, zone: tzinfo | None
) -> _NamedRange | None:
    """A year of weeks ending in the current one, or the days since the
    history began. None for a history with nothing in it."""
    if history.began_at is None:
        return None
    today = now.astimezone(zone).date()
    year_ago = today - timedelta(days=WEEKS * WEEK_DAYS + today.weekday())
    began = history.began_at.astimezone(zone).date()
    if began <= year_ago:
        return _NamedRange(DayRange(year_ago, today), "in the past year")
    return _NamedRange(DayRange(began, today), f"since {_day(began)}")


def decades_screen(
    history: History, releases: Iterable[Release], now: datetime, zone: tzinfo | None
) -> DecadesScreen | None:
    """Minutes listened by the decade each record first came out, over the
    listening screen's year. A listen counts toward the day it began on.
    None where no decade comes to a minute."""
    year = _year_window(history, now, zone)
    if year is None:
        return None
    seconds = seconds_by_year(year.days.listens(history, zone), releases)
    by_decade = seconds_by_decade(seconds)
    if not any(round(decade_s / 60) for decade_s in by_decade.values()):
        return None
    top_decade = max(by_decade, key=by_decade.__getitem__)
    top_year = max(seconds, key=seconds.__getitem__)
    share = by_decade[top_decade] / sum(by_decade.values())
    return DecadesScreen(
        heading=f"{_share_text(share, top_decade)} {year.text}",
        subheading=(
            f"Music from {top_year} was heard most, for "
            f"{_length_text(round(seconds[top_year] / 60))}."
        ),
        bars=tuple(
            _decade_bar(decade, round(by_decade.get(decade, 0) / 60))
            for decade in range(min(by_decade), max(by_decade) + 1, 10)
        ),
    )


def trace_screen(journal_dir: Path) -> TraceScreen | None:
    """The tracks of the sides heard in whichever of the last few journals
    heard the most of its record, the newest where two heard as much. One that
    heard too few tracks to read counts behind any that heard enough. Each
    track is its level a second at a time. None where none of them holds a
    track heard."""
    journals = sorted(journal_dir.glob("*.jsonl"), reverse=True)
    heard = (traced(path) for path in journals[:_JOURNALS_SEARCHED])
    fullest = max(
        (one for one in heard if one is not None),
        key=lambda one: (not is_sparse(_trace_of(one)), one.share_heard),
        default=None,
    )
    return None if fullest is None else _trace_of(fullest)


def _trace_of(one: Traced) -> TraceScreen:
    artist = one.release.artist
    return TraceScreen(
        heading=one.release.title,
        subheading=f"{artist}. {_TRACE_LEGEND}" if artist else _TRACE_LEGEND,
        lines=one.lines,
    )


_TRACE_LEGEND = "A line a track, rising with its level."

_JOURNALS_SEARCHED = 10
"""Back past the journals of the idle stretches and the restarts since the last
record."""


def clock_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ClockScreen | None:
    """Minutes listened in each hour of the day over the listening screen's
    year, a listen split across the minutes it ran through. None where no
    hour in that year comes to a minute."""
    year = _year_window(history, now, zone)
    if year is None:
        return None
    by_minute = seconds_by_minute(year.days.listens(history, zone), zone)
    seconds = seconds_by_hour(by_minute)
    minutes = tuple(round(hour_seconds / 60) for hour_seconds in seconds)
    if not any(minutes):
        return None
    parts = [0.0] * len(_PARTS_OF_DAY)
    for hour, hour_seconds in enumerate(seconds):
        parts[_part_of_day(hour)] += hour_seconds
    top_part = max(range(len(parts)), key=parts.__getitem__)
    share = parts[top_part] / sum(parts)
    busiest = max(range(HOURS), key=seconds.__getitem__)
    return ClockScreen(
        heading=(
            f"Records go on {'mostly' if share > 1 / 2 else 'most often'} "
            f"{_PARTS_OF_DAY[top_part]}"
        ),
        subheading=(
            f"The busiest hour {year.text} was {_hour_span(busiest)}, with "
            f"{_length_text(minutes[busiest])}."
        ),
        minutes=minutes,
        hands_at=likeliest_minute(by_minute, busiest),
    )


_PARTS_OF_DAY = ("in the morning", "in the afternoon", "in the evening", "at night")


def _part_of_day(hour: int) -> int:
    """Morning from 5, afternoon from noon, evening from 5 pm and night from
    9 pm, into the small hours."""
    if 5 <= hour < 12:
        return 0
    if 12 <= hour < 17:
        return 1
    if 17 <= hour < 21:
        return 2
    return 3


def _hour_span(hour: int) -> str:
    """As "8 to 9 pm", "11 am to noon" or "midnight to 1 am"."""
    start, end = _clock_hour(hour), _clock_hour((hour + 1) % HOURS)
    if start.endswith(end[-2:]) and start[0].isdigit() and end[0].isdigit():
        return f"{start[:-3]} to {end}"
    return f"{start} to {end}"


def _clock_hour(hour: int) -> str:
    if hour == 0:
        return "midnight"
    if hour == 12:
        return "noon"
    return f"{hour % 12} {'am' if hour < 12 else 'pm'}"


def connections_screen(releases: Sequence[Release]) -> ConnectionsScreen | None:
    """The records along a line by the year each first came out, and an arc
    from each record a name is credited on to the next one along the line it
    is credited on, as The Shape of Song joins each repeat to the next. A name
    is a person in a track's personnel or a company that did a stage of the
    record's making. None where no two records share one."""
    ordered = in_order_of_release(releases)
    shared = shared_credits(ordered)
    if not shared:
        return None
    top = shared[0]
    weights: dict[tuple[int, int], int] = {}
    marked: set[tuple[int, int]] = set()
    for credit in shared:
        for pair in zip(credit.indexes, credit.indexes[1:], strict=False):
            weights[pair] = weights.get(pair, 0) + 1
            if credit is top:
                marked.add(pair)
    linked = {place for credit in shared for place in credit.indexes}
    return ConnectionsScreen(
        heading=(
            f"{len(linked)} of {_counted(len(ordered), 'record')} share a credit "
            "with another"
        ),
        subheading=(f"{top.name} is credited on {len(top.indexes)}, drawn in black."),
        releases=len(ordered),
        arcs=tuple(
            Arc(start, end, shared=weight, marked=(start, end) in marked)
            for (start, end), weight in sorted(weights.items())
        ),
        decades=_decade_marks(ordered),
    )


def _decade_marks(ordered: list[Release]) -> tuple[tuple[int, str], ...]:
    marks: list[tuple[int, str]] = []
    for at, release in enumerate(ordered):
        if release.original_year is None:
            break
        decade = f"{release.original_year // 10 * 10}s"
        if not marks or marks[-1][1] != decade:
            marks.append((at, decade))
    return tuple(marks)


def collection_screen(
    history: History, releases: Sequence[Release], now: datetime, zone: tzinfo | None
) -> CollectionScreen | None:
    """How often each release in the collection was played over the
    listening screen's year, the most played first, so the grid reads as how
    much of the collection is played. None for an empty collection or
    history."""
    year = _year_window(history, now, zone)
    if year is None or not releases:
        return None
    counted = [
        (played.release, len(played.plays))
        for played in plays_of(history, releases, year.days, zone)
    ]
    plays = tuple(sorted((count for _, count in counted), reverse=True))
    played = sum(1 for count in plays if count)
    return CollectionScreen(
        heading=(
            f"{played or 'None'} of {_counted(len(plays), 'record')} played {year.text}"
        ),
        subheading=_most_played_text(counted),
        plays=plays,
    )


def genres_screen(
    history: History, releases: Iterable[Release], now: datetime, zone: tzinfo | None
) -> GenresScreen | None:
    """Minutes listened to each genre a week over the listening screen's
    year, the most listened to apart and the rest as one. A record of
    several genres is shared among them. None for fewer than three weeks, or
    where nothing in them is of a record Discogs gives a genre."""
    year = _year_window(history, now, zone)
    if year is None:
        return None
    if year.days.weeks < MIN_GENRE_WEEKS:
        return None
    seconds = weekly_seconds(
        year.days.listens(history, zone), releases, year.days, zone
    )
    if not seconds:
        return None
    ranked = sorted(seconds, key=lambda genre: sum(seconds[genre]), reverse=True)
    kept = {genre: seconds[genre] for genre in ranked[:GENRE_BANDS]}
    rest = [
        float(sum(week))
        for week in zip(
            *(seconds[genre] for genre in ranked[GENRE_BANDS:]), strict=True
        )
    ]
    if any(rest):
        kept[OTHER_GENRES] = rest
    total = sum(sum(week) for week in kept.values())
    return GenresScreen(
        heading=_led_text(kept, ranked[0], year.text),
        subheading=", ".join(
            f"{genre} {round(100 * sum(kept[genre]) / total)}%"
            for genre in ranked[:3]
            if genre in kept
        )
        + " of the time listened.",
        first_day=year.days.first_day,
        bands=tuple(
            GenreBand(genre, tuple(round(week / 60) for week in kept[genre]))
            for genre in _inside_out(list(kept))
        ),
    )


MIN_GENRE_WEEKS = 3
GENRE_BANDS = 5
OTHER_GENRES = "Other"


def _led_text(weekly: dict[str, list[float]], top: str, window: str) -> str:
    """How many of the weeks with a record on the genre listened to most
    led."""
    weeks = list(zip(*weekly.values(), strict=True))
    genres = list(weekly)
    played = [week for week in weeks if any(week)]
    led = sum(1 for week in played if genres[week.index(max(week))] == top)
    return f"{top} led {led} of {_counted(len(played), 'week')} {window}"


def _inside_out(ranked: list[str]) -> list[str]:
    """The first in the middle, the rest alternately above and below it, as
    Byron placed the heaviest layers inside."""
    order: list[str] = []
    for at, genre in enumerate(ranked):
        if at % 2:
            order.insert(0, genre)
        else:
            order.append(genre)
    return order


def most_played_screen(
    history: History, releases: Iterable[Release], now: datetime, zone: tzinfo | None
) -> MostPlayedScreen | None:
    """The records played most in the last 30 days, today among them, ties to
    the one played last. None where no record in the collection was played in
    them."""
    today = now.astimezone(zone).date()
    days = DayRange(today - timedelta(days=MOST_PLAYED_DAYS - 1), today)
    ranked = sorted(
        (one for one in plays_of(history, releases, days, zone) if one.plays),
        key=lambda one: (len(one.plays), one.plays[-1]),
        reverse=True,
    )
    if not ranked:
        return None
    total = sum(len(one.plays) for one in ranked)
    return MostPlayedScreen(
        heading=f"Most played in the last {MOST_PLAYED_DAYS} days",
        subheading=(f"{_counted(len(ranked), 'record')}, {_counted(total, 'play')}"),
        rows=tuple(
            MostPlayedRow(
                title=one.release.title,
                artist=one.release.artist,
                plays=len(one.plays),
            )
            for one in ranked[:MOST_PLAYED_ROWS]
        ),
    )


MOST_PLAYED_DAYS = 30
MOST_PLAYED_ROWS = 5


def _most_played_text(counted: list[tuple[Release, int]]) -> str | None:
    """The record played most, or how many share the most. None where none
    was played more than once."""
    most = max(count for _, count in counted)
    if most < 2:
        return None
    top = [release for release, count in counted if count == most]
    if len(top) > 1:
        return f"{len(top)} records were played most, {most} times each."
    return f"{top[0].title} was played most, {most} times."


def _share_text(share: float, decade: int) -> str:
    if share == 1:
        return f"All the {decade}s"
    if share > 1 / 2:
        return f"Mostly the {decade}s"
    return f"More of the {decade}s than any other decade"


def _decade_bar(decade: int, minutes: int) -> DecadeBar:
    if not minutes:
        amount = ""
    elif minutes < 60:
        amount = f"{minutes} min"
    else:
        amount = f"{round(minutes / 60)} h"
    return DecadeBar(decade=f"{decade}s", minutes=minutes, amount=amount)


_RECENT_RECORDS = 10
"""How far back to look for a record with a place known, the most recent first."""


def origins_screen(
    release: Release, places: Mapping[int, Place], home: Place | None
) -> OriginsScreen | None:
    """One origin a company, with every stage the record credits it with.
    None where no company the record credits with a stage is placed."""
    origins = origins_of(release, places)
    if not origins:
        return None
    return OriginsScreen(
        title=release.title, artist=release.artist, origins=origins, home=home
    )


def distance_screen(
    history: History,
    releases: Iterable[Release],
    home: Place | None,
    now: datetime,
    zone: tzinfo | None,
    *,
    units: Units = Units.IMPERIAL,
) -> DistanceScreen | None:
    """The groove traced since the history began, with a city as far from
    ``home`` where one is. None for a history with nothing in it."""
    if history.began_at is None:
        return None
    groove = groove_traced(history.playbacks, releases)
    began = history.began_at.astimezone(zone).date()
    window = f"since {_day(began, today=now.astimezone(zone).date())}"
    if not groove.turns:
        return DistanceScreen(heading=f"Nothing spun {window}", subheading=None)
    city = None if home is None else city_as_far(groove.km, home)
    turns = f"{groove.turns:,} {_plural(groove.turns, 'turn')} of the platter"
    return DistanceScreen(
        heading=f"{units.text(groove.km)} of groove {window}",
        subheading=(
            f"{turns}."
            if city is None
            else f"{turns}, far enough to reach {city.name}!"
        ),
    )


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
