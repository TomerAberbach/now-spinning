"""The idle rotation: what the panel shows between records, built from the
listening history."""

from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import NamedTuple

from ...clock import utc_now
from ...collection.collection import Collection
from ...collection.places import Place, PlaceLocator
from ...collection.release import (
    PRESSED_BY,
    RECORDED_AT,
    Company,
    Release,
    Track,
    VinylFormat,
    release_of,
)
from ...history import History, HistoryReader
from ...history.lines import ListenLine, PlaybackLine
from ...idle_slot import IdleSlot, slots_from
from ...journal.entries import (
    CollectionRelease,
    Levels,
    PlayheadReset,
    PlayheadResume,
    PlayheadSeeded,
    TurntableTransitioned,
)
from ...journal.reader import LevelRun, lay
from ...journal.reader import lines as journal_lines
from ...thread import to_thread
from ...units import Units
from .cities import city_as_far
from .groove import groove_traced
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
    Origin,
    OriginsScreen,
    Stage,
    TraceLine,
    TraceScreen,
    is_end_of_record,
    is_idle,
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
        locator: PlaceLocator | None = None,
        home: Place | None = None,
        units: Units = Units.IMPERIAL,
        journal_dir: Path | None = None,
        wall_clock: Callable[[], datetime] = utc_now,
        zone: tzinfo | None = None,
    ):
        """``collection`` gives each side its size and speed and each record
        the companies that made it, ``locator`` places the companies, and
        ``home`` is what the distance is compared with and is marked on the
        map of where a record was made. ``units`` writes the distance.
        ``journal_dir`` holds the journals whose level trace the last record's
        tracks are drawn from."""
        self._history_reader = history_reader
        self._collection = collection
        self._locator = locator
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

    async def next_screen(self, showing: Drawable | None, first: IdleSlot) -> Drawable:
        """The slots are tried in rotation order from ``first``, passing over a
        screen too sparse to read. Where no slot has a screen left, an end of
        record is painted again and anything else gives way to a blank."""
        screen = await self._first_of(
            slots_from(first), lambda screen: not is_sparse(screen)
        )
        if screen is not None:
            return screen
        if showing is not None and (
            is_end_of_record(showing) or (is_idle(showing) and not is_sparse(showing))
        ):
            return showing
        return BlankScreen()

    async def screen_of(self, slot: IdleSlot) -> Drawable | None:
        """``slot``'s screen, however sparse, or None where it has nothing to
        show."""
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
            screen = await self._screen(slot, history, releases, now)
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
        locator = self._locator
        if locator is None:
            return None
        recent = await to_thread(
            recently_played, history, releases, count=_RECENT_RECORDS
        )
        self._look_up(
            locator,
            (company for release in recent for company in making_companies(release)),
        )
        for release in recent:
            known = locator.known(making_companies(release))
            if (screen := origins_screen(release, known, self._home)) is not None:
                return screen
        return None

    def _look_up(self, locator: PlaceLocator, companies: Iterable[Company]) -> None:
        """Once at a time, and for as long as the lookups take, because
        nothing waits on them. The locator skips a company already asked
        about."""
        if self._lookups is not None and not self._lookups.done():
            return
        self._lookups = asyncio.create_task(
            locator.places(list(companies), bounded=False), name="idle-places"
        )

    async def aclose(self) -> None:
        if (lookups := self._lookups) is not None:
            lookups.cancel()
            await asyncio.gather(lookups, return_exceptions=True)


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


_WEEK_DAYS = 7


def listening_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ListeningScreen | None:
    """A year of weeks ending in the current one, or the weeks since the
    history began. A listen counts toward the day it began on. None for a
    history with nothing in it."""
    window = _year_window(history, now, zone)
    if window is None:
        return None
    first_day = window.first_day
    minutes = _daily_minutes(history.listens, first_day, window.today, zone)
    return ListeningScreen(
        heading=(
            f"{_hours_text(sum(minutes))} of spinning {window.text}"
            if any(minutes)
            else f"Nothing spun {window.text}"
        ),
        subheading=_busiest_text(first_day, minutes),
        first_day=first_day,
        minutes=minutes,
    )


WEEKS = 52
"""Before the current week, as a year of contributions is drawn."""


class _Window(NamedTuple):
    first_day: date
    today: date
    text: str
    """As a heading ends: "in the past year"."""

    def listens(self, history: History, zone: tzinfo | None) -> Iterator[ListenLine]:
        """The listens that began in the window."""
        return (
            listen
            for listen in history.listens
            if _local_day(listen, zone) >= self.first_day
        )


def _year_window(
    history: History, now: datetime, zone: tzinfo | None
) -> _Window | None:
    """A year of weeks ending in the current one, or the days since the
    history began. None for a history with nothing in it."""
    if history.began_at is None:
        return None
    today = now.astimezone(zone).date()
    year_ago = today - timedelta(days=WEEKS * _WEEK_DAYS + today.weekday())
    began = history.began_at.astimezone(zone).date()
    if began <= year_ago:
        return _Window(year_ago, today, "in the past year")
    return _Window(began, today, f"since {_day(began)}")


def decades_screen(
    history: History, releases: Iterable[Release], now: datetime, zone: tzinfo | None
) -> DecadesScreen | None:
    """Minutes listened by the decade each record first came out, over the
    listening screen's year. A listen counts toward the day it began on.
    None where no decade comes to a minute."""
    window = _year_window(history, now, zone)
    if window is None:
        return None
    years = {
        release.discogs_id: release.original_year
        for release in releases
        if release.original_year is not None
    }
    seconds: defaultdict[int, float] = defaultdict(float)
    for listen in window.listens(history, zone):
        year = years.get(listen.release_id) if listen.release_id else None
        if year is not None:
            seconds[year] += listen.seconds
    by_decade: defaultdict[int, float] = defaultdict(float)
    for year, year_seconds in seconds.items():
        by_decade[year // 10 * 10] += year_seconds
    if not any(round(decade_s / 60) for decade_s in by_decade.values()):
        return None
    top_decade = max(by_decade, key=by_decade.__getitem__)
    top_year = max(seconds, key=seconds.__getitem__)
    share = by_decade[top_decade] / sum(by_decade.values())
    return DecadesScreen(
        heading=f"{_share_text(share, top_decade)} {window.text}",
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
    traced = (_traced(path) for path in journals[:_JOURNALS_SEARCHED])
    fullest = max(
        (journal_traced for journal_traced in traced if journal_traced is not None),
        key=lambda journal_traced: (
            not is_sparse(journal_traced.screen),
            journal_traced.share_heard,
        ),
        default=None,
    )
    return None if fullest is None else fullest.screen


_JOURNALS_SEARCHED = 10
"""Back past the journals of the idle stretches and the restarts since the last
record."""

MIN_TRACK_S = 30.0
"""Shorter stretches of music are a needle settling or a run-out's click."""


class _Traced(NamedTuple):
    screen: TraceScreen
    share_heard: float
    """The share of the record's tracklist heard, a track heard in part
    counting for the part of its line drawn."""


def _traced(path: Path) -> _Traced | None:
    """A stretch is the time the turntable spent in playing, from a resume to
    the silence after it, and the playhead's entries place each stretch in the
    tracklist. A track heard across several stretches, either side of a quiet
    passage, is one line."""
    played = _read_played(path)
    if played is None:
        return None
    heard = _heard(played)
    release = played.release
    sides = {track.side for track in release.tracks if track.position in heard}
    tracks = [track for track in release.tracks if track.side in sides]
    if not tracks:
        return None
    lines = _lines(tracks, heard)
    screen = TraceScreen(
        heading=release.title,
        subheading=f"{release.artist}. {_TRACE_LEGEND}"
        if release.artist
        else _TRACE_LEGEND,
        lines=lines,
    )
    drawn = sum(line.end - line.start for line in lines if line is not None)
    return _Traced(screen, drawn / len(release.tracks))


_TRACE_LEGEND = "A line a track, rising with its level."


class _Played(NamedTuple):
    release: Release
    """The release the playhead was last on."""
    began: float
    """Where the journal's first block begins."""
    block_ms: int
    """The shortest block in the journal."""
    runs: list[LevelRun]
    """The runs heard while playing, and the one on either side."""
    stretches: list[tuple[float, float]]
    """Each long enough to be music."""
    timeline: _Timeline


def _read_played(path: Path) -> _Played | None:
    """None where the journal cannot be read or the playhead was on no release
    it lists."""
    began = math.inf
    block_ms: int | None = None
    # A process can sit idle for weeks in one journal, so the levels heard
    # outside playing are dropped as they are read.
    runs: list[LevelRun] = []
    last_run: LevelRun | None = None
    keeping_until: float | None = None
    stretches: list[tuple[float, float]] = []
    timeline = _Timeline()
    releases: dict[int, Release] = {}
    playing_since: float | None = None
    playing_from = -math.inf
    try:
        for line in journal_lines(path):
            match line.entry:
                case Levels() as entry:
                    run = LevelRun.ending_at(line.t, entry.block_ms, entry.dbfs)
                    began = min(began, run.start_t)
                    block_ms = min(block_ms or entry.block_ms, entry.block_ms)
                    if playing_since is not None or keeping_until is not None:
                        runs.append(run)
                    if keeping_until is not None and run.start_t >= keeping_until:
                        keeping_until = None
                    last_run = run
                case TurntableTransitioned(to_state="playing"):
                    playing_since = playing_from = line.t
                    if last_run is not None and (not runs or runs[-1] != last_run):
                        runs.append(last_run)
                case TurntableTransitioned() if playing_since is not None:
                    if line.t - playing_since >= MIN_TRACK_S:
                        stretches.append((playing_since, line.t))
                    playing_since = None
                    keeping_until = line.t
                case CollectionRelease() as entry:
                    release = release_of(entry)
                    releases[release.discogs_id] = release
                case PlayheadSeeded(
                    release_id=release_id, position=position, started_t=started_t
                ):
                    # A needle dropped inside a track seeds a start before
                    # the drop, inside whatever played before it, so the
                    # track is placed from the drop, that far into it.
                    since = max(started_t, playing_from)
                    timeline.set(since, (release_id, position), since - started_t)
                case PlayheadResume(release_id=int(release_id), position=str(position)):
                    timeline.set(line.t, (release_id, position))
                case PlayheadResume() | PlayheadReset():
                    timeline.set(line.t, None)
                case _:
                    pass
    except (OSError, TypeError, ValueError):
        return None
    release_id = timeline.last_release_id
    if release_id is None or (release := releases.get(release_id)) is None:
        return None
    return _Played(release, began, block_ms or 100, runs, stretches, timeline)


class _TrackHeard(NamedTuple):
    seconds: list[float]
    offset_s: float
    """How far into the track the first of it heard began."""


def _heard(played: _Played) -> dict[str, _TrackHeard]:
    """Each track of the release heard for long enough, by position, its
    pieces joined in the order played."""
    if not played.runs:
        return {}
    # The time base counts from the process's start, so the blocks are counted
    # from the journal's first rather than from there.
    runs = [
        LevelRun(run.start_t - played.began, run.block_ms, run.dbfs)
        for run in played.runs
    ]
    blocks_a_second = 1000 / played.block_ms

    def block_at(t: float) -> int:
        return round((t - played.began) * blocks_a_second)

    # How far into each track its first piece began, and its block levels.
    block_levels: dict[str, tuple[float, list[float]]] = {}
    for piece in played.timeline.pieces(played.stretches):
        release_id, position = piece.on
        if release_id != played.release.discogs_id:
            continue
        _, track_levels = block_levels.setdefault(position, (piece.offset_s, []))
        track_levels += lay(
            runs, played.block_ms, range(block_at(piece.start), block_at(piece.end))
        )
    per_second = max(1, round(blocks_a_second))
    return {
        position: _TrackHeard(seconds, offset_s)
        for position, (offset_s, track_levels) in block_levels.items()
        if len(seconds := _seconds(track_levels, per_second)) >= MIN_TRACK_S
    }


def _lines(
    tracks: Sequence[Track], heard: Mapping[str, _TrackHeard]
) -> tuple[TraceLine | None, ...]:
    """A line for each track heard, scaled to the record's levels and placed
    in the track's duration, and None for each track unheard."""
    scaled = _scaled(
        {position: track_heard.seconds for position, track_heard in heard.items()}
    )
    return tuple(
        None
        if (track_heard := heard.get(track.position)) is None
        else TraceLine(
            scaled[track.position],
            *_span(
                track_heard.offset_s,
                len(track_heard.seconds),
                len(scaled[track.position]),
                track.duration_ms,
            ),
        )
        for track in tracks
    )


_OnTrack = tuple[int, str] | None
"""The release id and position of the track the playhead is on, or None for
none."""


class _Change(NamedTuple):
    since: float
    on: _OnTrack
    offset_s: float
    """How far into the track ``since`` is."""


class _Piece(NamedTuple):
    on: tuple[int, str]
    start: float
    end: float
    offset_s: float
    """How far into the track the piece starts."""


class _Timeline:
    """Which track the playhead was on from when, as its entries record it.
    An entry is in force from its moment on and replaces what an earlier entry
    said of the time after it: a seed corrects a track from the start it
    names, which can be before the resume that guessed otherwise."""

    def __init__(self) -> None:
        self._changes: list[_Change] = []

    @property
    def last_release_id(self) -> int | None:
        return next(
            (change.on[0] for change in reversed(self._changes) if change.on), None
        )

    def set(self, since: float, on: _OnTrack, offset_s: float = 0.0) -> None:
        while self._changes and self._changes[-1].since >= since:
            self._changes.pop()
        self._changes.append(_Change(since, on, offset_s))

    def pieces(self, stretches: Iterable[tuple[float, float]]) -> Iterator[_Piece]:
        """Each stretch cut where the playhead moved to another track with no
        gap between, a piece for each track it was on. The part of a stretch
        before the playhead was on a track is left out."""
        for start, end in stretches:
            on: _OnTrack = None
            cut, offset_s = start, 0.0
            for change in self._changes:
                if change.since >= end:
                    break
                if change.since <= start:
                    on, offset_s = change.on, change.offset_s + start - change.since
                    continue
                if on is not None:
                    yield _Piece(on, cut, change.since, offset_s)
                on, cut, offset_s = change.on, change.since, change.offset_s
            if on is not None:
                yield _Piece(on, cut, end, offset_s)


def _seconds(levels: list[float], per_second: int) -> list[float]:
    """The level of each second, the mean of the seconds around it, so the
    line follows the music's rise and fall rather than each beat."""
    seconds = [
        sum(levels[at : at + per_second]) / per_second
        for at in range(0, len(levels) - per_second + 1, per_second)
    ]
    reach = _SMOOTHING_S // 2
    around = (
        seconds[max(0, at - reach) : at + reach + 1] for at in range(len(seconds))
    )
    return [sum(window) / len(window) for window in around]


_SMOOTHING_S = 7


def _scaled(lines: Mapping[str, list[float]]) -> dict[str, tuple[float, ...]]:
    """From 0 at the quietest twentieth of the record's seconds to 1 at its
    loudest, so a quiet record rises as far as a loud one, each line without
    the quiet at either end of it. The turntable stays in playing a few
    seconds into the silence after a track, and a line that fell to nothing
    there would end in a cliff."""
    ordered_levels = sorted(level for line in lines.values() for level in line)
    low = ordered_levels[len(ordered_levels) // 20]
    span = max(ordered_levels[-1] - low, 1.0)
    return {
        key: tuple(
            _without_quiet_ends(
                [round(min(1.0, max(0.0, (level - low) / span)), 3) for level in line]
            )
        )
        for key, line in lines.items()
    }


def _without_quiet_ends(line: list[float]) -> list[float]:
    loud = [at for at, level in enumerate(line) if level >= QUIET]
    return line[loud[0] : loud[-1] + 1] if loud else line


QUIET = 0.15
"""Of the record's range, below which a second at a line's end is trimmed."""


def _span(
    offset_s: float, heard_s: int, drawn_s: int, duration_ms: int | None
) -> tuple[float, float]:
    """Where in the track's duration its line runs, as fractions of the width.
    An end heard to within ``COMPLETE_S`` of the track's is drawn at it, and a
    track of no known duration spans the width."""
    if duration_ms is None:
        return 0.0, 1.0
    duration_s = duration_ms / 1000
    start = 0.0 if offset_s <= COMPLETE_S else min(offset_s / duration_s, 1.0)
    if offset_s + heard_s >= duration_s - COMPLETE_S:
        return round(start, 3), 1.0
    return round(start, 3), round(min(start + drawn_s / duration_s, 1.0), 3)


COMPLETE_S = 20.0
"""How far from either end of its duration a track may be heard from and to and
still be drawn from or to that end: a fade into the gap ends the stretch early,
and a published duration can be seconds off the pressing's."""


def clock_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ClockScreen | None:
    """Minutes listened in each hour of the day over the listening screen's
    year, a listen split across the minutes it ran through. None where no
    hour in that year comes to a minute."""
    window = _year_window(history, now, zone)
    if window is None:
        return None
    by_minute = [0.0] * _MINUTES_A_DAY
    for listen in window.listens(history, zone):
        for minute, minute_seconds in _minutes_of(listen, zone):
            by_minute[minute] += minute_seconds
    seconds = [sum(by_minute[hour * 60 : (hour + 1) * 60]) for hour in range(_HOURS)]
    minutes = tuple(round(hour_seconds / 60) for hour_seconds in seconds)
    if not any(minutes):
        return None
    parts = [0.0] * len(_PARTS_OF_DAY)
    for hour, hour_seconds in enumerate(seconds):
        parts[_part_of_day(hour)] += hour_seconds
    top_part = max(range(len(parts)), key=parts.__getitem__)
    share = parts[top_part] / sum(parts)
    busiest = max(range(_HOURS), key=seconds.__getitem__)
    return ClockScreen(
        heading=(
            f"Records go on {'mostly' if share > 1 / 2 else 'most often'} "
            f"{_PARTS_OF_DAY[top_part]}"
        ),
        subheading=(
            f"The busiest hour {window.text} was {_hour_span(busiest)}, with "
            f"{_length_text(minutes[busiest])}."
        ),
        minutes=minutes,
        hands_at=_likeliest_minute(by_minute, busiest),
    )


_HOURS = 24
_MINUTES_A_DAY = 24 * 60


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


def _likeliest_minute(by_minute: list[float], hour: int) -> int:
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
    start, end = _clock_hour(hour), _clock_hour((hour + 1) % _HOURS)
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
    ordered = sorted(
        releases,
        key=lambda release: (
            release.original_year is None,
            release.original_year or 0,
            release.title,
        ),
    )
    credited: dict[tuple[str, str], list[int]] = {}
    names: dict[tuple[str, str], str] = {}
    for at, release in enumerate(ordered):
        for key, name in _credited_names(release).items():
            credited.setdefault(key, []).append(at)
            names[key] = name
    shared = {key: places for key, places in credited.items() if len(places) > 1}
    if not shared:
        return None
    top_key = max(shared, key=lambda key: (len(shared[key]), names[key]))
    weights: dict[tuple[int, int], int] = {}
    marked: set[tuple[int, int]] = set()
    for key, places in shared.items():
        for pair in zip(places, places[1:], strict=False):
            weights[pair] = weights.get(pair, 0) + 1
            if key == top_key:
                marked.add(pair)
    linked = {place for places in shared.values() for place in places}
    return ConnectionsScreen(
        heading=(
            f"{len(linked)} of {_counted(len(ordered), 'record')} share a credit "
            "with another"
        ),
        subheading=(
            f"{names[top_key]} is credited on {len(shared[top_key])}, drawn in black."
        ),
        releases=len(ordered),
        arcs=tuple(
            Arc(start, end, shared=weight, marked=(start, end) in marked)
            for (start, end), weight in sorted(weights.items())
        ),
        decades=_decade_marks(ordered),
    )


def _credited_names(release: Release) -> dict[tuple[str, str], str]:
    """Each name the record credits, keyed a person by the name, since
    Discogs gives personnel no ID, and a company by its Discogs ID."""
    people = {
        ("person", person.name): person.name
        for track in release.tracks
        for person in track.personnel
    }
    companies = {
        ("company", f"{company.discogs_id}"): company.name
        for company in making_companies(release)
    }
    return people | companies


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
    window = _year_window(history, now, zone)
    if window is None or not releases:
        return None
    counted = [
        (release, _plays_since(history, release.discogs_id, window.first_day, zone))
        for release in releases
    ]
    plays = tuple(sorted((count for _, count in counted), reverse=True))
    played = sum(1 for count in plays if count)
    return CollectionScreen(
        heading=(
            f"{played or 'None'} of {_counted(len(plays), 'record')} played "
            f"{window.text}"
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
    window = _year_window(history, now, zone)
    if window is None:
        return None
    weeks = (window.today - window.first_day).days // _WEEK_DAYS + 1
    if weeks < MIN_GENRE_WEEKS:
        return None
    genres_of = {
        release.discogs_id: release.genres for release in releases if release.genres
    }
    seconds: dict[str, list[float]] = {}
    for listen in window.listens(history, zone):
        genres = genres_of.get(listen.release_id) if listen.release_id else None
        if not genres:
            continue
        week = (_local_day(listen, zone) - window.first_day).days // _WEEK_DAYS
        share = listen.seconds / len(genres)
        for genre in genres:
            seconds.setdefault(genre, [0.0] * weeks)[week] += share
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
        heading=_led_text(kept, ranked[0], window.text),
        subheading=", ".join(
            f"{genre} {round(100 * sum(kept[genre]) / total)}%"
            for genre in ranked[:3]
            if genre in kept
        )
        + " of the time listened.",
        first_day=window.first_day,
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
    first_day = now.astimezone(zone).date() - timedelta(days=MOST_PLAYED_DAYS - 1)
    by_id = {release.discogs_id: release for release in releases}
    counted: list[tuple[int, datetime, Release]] = []
    for release_id, release_plays in history.plays.items():
        release = by_id.get(release_id)
        plays = _plays_since(history, release_id, first_day, zone)
        if release is not None and plays:
            counted.append((plays, release_plays.last_at, release))
    if not counted:
        return None
    counted.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    total = sum(count for count, _, _ in counted)
    return MostPlayedScreen(
        heading=f"Most played in the last {MOST_PLAYED_DAYS} days",
        subheading=(f"{_counted(len(counted), 'record')}, {_counted(total, 'play')}"),
        rows=tuple(
            MostPlayedRow(title=release.title, artist=release.artist, plays=count)
            for count, _, release in counted[:MOST_PLAYED_ROWS]
        ),
    )


MOST_PLAYED_DAYS = 30
MOST_PLAYED_ROWS = 5


def _plays_since(
    history: History, release_id: int, first_day: date, zone: tzinfo | None
) -> int:
    release_plays = history.plays.get(release_id)
    if release_plays is None:
        return 0
    return sum(1 for at in release_plays.at if at.astimezone(zone).date() >= first_day)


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


def _local_day(listen: ListenLine, zone: tzinfo | None) -> date:
    return listen.started_at.astimezone(zone).date()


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


def recently_played(
    history: History, releases: Iterable[Release], *, count: int
) -> list[Release]:
    """The records played most recently, the latest first, as the collection
    has them."""
    latest = {
        release_id: release_plays.last_at
        for release_id, release_plays in history.plays.items()
    }
    by_id = {release.discogs_id: release for release in releases}
    newest_first = sorted(
        latest, key=lambda release_id: latest[release_id], reverse=True
    )
    return [by_id[release_id] for release_id in newest_first if release_id in by_id][
        :count
    ]


def making_companies(release: Release) -> list[Company]:
    return [company for company in release.companies if company.role in STAGE_ROLES]


STAGE_ROLES = {
    RECORDED_AT: Stage.RECORDED,
    "Overdubbed At": Stage.RECORDED,
    "Mixed At": Stage.MIXED,
    "Edited At": Stage.MIXED,
    "Mastered At": Stage.MASTERED,
    "Remastered At": Stage.MASTERED,
    "Lacquer Cut At": Stage.CUT,
    "Plated At": Stage.PLATED,
    PRESSED_BY: Stage.PRESSED,
    "Printed By": Stage.PRINTED,
}
"""The roles Discogs credits a company with that name where a stage happened. The
rest, a copyright or a distributor, name an office."""


def origins_screen(
    release: Release, places: Mapping[int, Place], home: Place | None
) -> OriginsScreen | None:
    """One origin a company, with every stage the record credits it with.
    None where no company the record credits with a stage is placed."""
    made: dict[int, tuple[str, set[Stage]]] = {}
    for company in making_companies(release):
        if company.discogs_id in places:
            _, stages = made.setdefault(company.discogs_id, (company.name, set()))
            stages.add(STAGE_ROLES[company.role])
    if not made:
        return None
    rank = {stage: at for at, stage in enumerate(Stage)}
    origins = sorted(
        (
            Origin(
                company=name,
                stages=tuple(sorted(stages, key=rank.__getitem__)),
                place=places[company_id],
            )
            for company_id, (name, stages) in made.items()
        ),
        key=lambda origin: rank[origin.stages[0]],
    )
    return OriginsScreen(
        title=release.title, artist=release.artist, origins=tuple(origins), home=home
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
    by_id = {release.discogs_id: release for release in releases}
    groove = groove_traced(
        history.playbacks, lambda playback: _format_of(playback, by_id)
    )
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


def _format_of(playback: PlaybackLine, by_id: dict[int, Release]) -> VinylFormat | None:
    release = by_id.get(playback.release_id) if playback.release_id else None
    if release is None or playback.side is None:
        return None
    return release.format_of(playback.side)


def _daily_minutes(
    listens: Iterable[ListenLine], first_day: date, last_day: date, zone: tzinfo | None
) -> tuple[int, ...]:
    """Minutes listened on each day from ``first_day`` through ``last_day``."""
    seconds = [0.0] * ((last_day - first_day).days + 1)
    for listen in listens:
        day = (_local_day(listen, zone) - first_day).days
        if 0 <= day < len(seconds):
            seconds[day] += listen.seconds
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
