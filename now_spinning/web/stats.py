from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Route

from ..clock import utc_now
from ..collection.reader import CollectionRead
from ..config import Config
from ..files import Version, version
from ..history import History
from ..history.lines import ListenLine, PlaybackLine
from ..notify.eink.land import LAND_PATH
from ..place import Place
from ..stats.clock import seconds_by_hour, seconds_by_minute
from ..stats.credits import in_order_of_release, shared_credits
from ..stats.day_range import DayRange, local_day
from ..stats.decades import seconds_by_decade, seconds_by_year
from ..stats.genres import weekly_seconds
from ..stats.groove import groove_traced
from ..stats.listening import seconds_by_day
from ..stats.plays import PlayedRelease, plays_of
from ..stats.trace import Traced, TraceLine, traced
from ..thread import to_thread
from ..units import Units
from .answers import answered, refused
from .install import Install
from .origins import OriginAnswer, origins_known, place_cache


class RangeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first: date | None = None
    """None for what ``days`` makes it."""
    last: date | None = None
    """None for today."""
    days: Annotated[int, Field(gt=0)] | Literal["all"] = 365
    """How many there are through the last, where no first is asked for."""


class ReleaseStats(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    cover_image: str | None
    original_year: int | None
    genres: tuple[str, ...]
    plays: int
    seconds: float
    hour_seconds: tuple[float, ...]
    """In each hour of the day, from midnight."""
    groove: str
    groove_km: float


class GenreStats(BaseModel):
    genre: str
    week_seconds: tuple[float, ...]
    """From the range's first day."""


class DecadeStats(BaseModel):
    decade: int
    seconds: float


class RangeStatsAnswer(BaseModel):
    """What was listened to over the days from the first through the last."""

    first: date
    last: date
    day_seconds: tuple[float, ...]
    hour_seconds: tuple[float, ...]
    decades: tuple[DecadeStats, ...]
    """From the first listened to through the last, none left out."""
    genres: tuple[GenreStats, ...]
    """The most listened to first."""
    groove: str
    turns: int
    releases: tuple[ReleaseStats, ...]
    """Every release in the collection, the most played first."""


class RangeAnswer(BaseModel):
    stats: RangeStatsAnswer | None
    """None where the history is off or empty."""


class CreditAnswer(BaseModel):
    name: str
    indexes: tuple[int, ...]
    """Of the releases it is credited on."""


class ConnectedRelease(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    original_year: int | None


class ConnectionsAnswer(BaseModel):
    releases: tuple[ConnectedRelease, ...]
    """By the year each first came out."""
    credits: tuple[CreditAnswer, ...]
    """The names on more than one, the one on the most first."""


class ReleaseOrigins(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    origins: tuple[OriginAnswer, ...]


class OriginsAnswer(BaseModel):
    home: Place | None
    releases: tuple[ReleaseOrigins, ...]
    """Those with an origin known, the most recently played first."""


class TraceTrack(BaseModel):
    position: str
    title: str
    line: TraceLine | None
    """None for a track unheard."""


class TraceAnswer(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    tracks: tuple[TraceTrack, ...]


class TracesAnswer(BaseModel):
    traces: tuple[TraceAnswer, ...]
    """The newest first."""


def stats_routes(config: Config, install: Install) -> list[Route]:
    traces = _Traces(config)

    async def over_range(request: Request) -> Response:
        try:
            query = RangeQuery.model_validate(dict(request.query_params))
        except ValidationError:
            return refused(400, "that is no range of days")
        history = await install.history()
        read = await install.collection()
        return await to_thread(_over_range, query, history, read, config.units)

    async def connections(_: Request) -> Response:
        return await to_thread(_connections, await install.collection())

    async def origins(_: Request) -> Response:
        read = await install.collection()
        history = await install.history() or History()
        return await to_thread(_origins, config, read, history)

    async def land(_: Request) -> Response:
        return FileResponse(LAND_PATH, headers={"Cache-Control": "max-age=86400"})

    async def all_traces(_: Request) -> Response:
        return answered(TracesAnswer(traces=await traces.read()))

    return [
        Route("/stats", over_range),
        Route("/stats/connections", connections),
        Route("/stats/origins", origins),
        Route("/stats/land", land),
        Route("/stats/traces", all_traces),
    ]


def _over_range(
    query: RangeQuery, history: History | None, read: CollectionRead, units: Units
) -> Response:
    if history is None or history.began_at is None:
        return answered(RangeAnswer(stats=None))
    if query.first is not None and query.last is not None and query.last < query.first:
        return refused(400, "the last day is before the first")
    days = _days(query, history.began_at, utc_now())
    return answered(RangeAnswer(stats=_stats(history, read, days, units)))


def _days(query: RangeQuery, began_at: datetime, now: datetime) -> DayRange:
    """Within the days the history covers, so a range is never longer than
    there is anything to say of. One wholly outside them is the nearest day of
    theirs to it."""
    today = local_day(now, _ZONE)
    # The clock may have been ahead when the history began.
    began = min(local_day(began_at, _ZONE), today)
    last = min(max(query.last or today, began), today)
    if query.first is not None:
        return DayRange(min(max(query.first, began), last), last)
    covered = DayRange(began, last)
    if query.days == "all":
        return covered
    count = min(query.days, covered.count)
    return DayRange(last - timedelta(days=count - 1), last)


_ZONE: tzinfo | None = None
"""The machine's own, as the panel's screens read days."""


def _stats(
    history: History, read: CollectionRead, days: DayRange, units: Units
) -> RangeStatsAnswer:
    releases = read.releases
    listens = list(days.listens(history, _ZONE))
    playbacks = list(days.playbacks(history, _ZONE))
    decades = seconds_by_decade(seconds_by_year(listens, releases))
    genres = weekly_seconds(listens, releases, days, _ZONE)
    groove = groove_traced(playbacks, releases)
    return RangeStatsAnswer(
        first=days.first_day,
        last=days.last_day,
        day_seconds=tuple(seconds_by_day(listens, days, _ZONE)),
        hour_seconds=tuple(seconds_by_hour(seconds_by_minute(listens, _ZONE))),
        decades=tuple(
            DecadeStats(decade=decade, seconds=decades.get(decade, 0.0))
            for decade in range(min(decades), max(decades) + 1, 10)
        )
        if decades
        else (),
        genres=tuple(
            GenreStats(genre=genre, week_seconds=tuple(genres[genre]))
            for genre in sorted(genres, key=lambda one: sum(genres[one]), reverse=True)
        ),
        groove=units.text(groove.km),
        turns=groove.turns,
        releases=tuple(
            sorted(
                _release_stats(
                    plays_of(history, releases, days, _ZONE), listens, playbacks, units
                ),
                key=lambda one: (one.plays, one.seconds),
                reverse=True,
            )
        ),
    )


def _release_stats(
    played_releases: Iterable[PlayedRelease],
    listens: Iterable[ListenLine],
    playbacks: Iterable[PlaybackLine],
    units: Units,
) -> list[ReleaseStats]:
    listens_of: defaultdict[int | None, list[ListenLine]] = defaultdict(list)
    for listen in listens:
        listens_of[listen.release_id].append(listen)
    playbacks_of: defaultdict[int | None, list[PlaybackLine]] = defaultdict(list)
    for playback in playbacks:
        playbacks_of[playback.release_id].append(playback)
    stats: list[ReleaseStats] = []
    for played in played_releases:
        release = played.release
        groove = groove_traced(playbacks_of[release.discogs_id], (release,))
        hours = seconds_by_hour(
            seconds_by_minute(listens_of[release.discogs_id], _ZONE)
        )
        stats.append(
            ReleaseStats(
                discogs_id=release.discogs_id,
                title=release.title,
                artist=release.artist,
                cover_image=release.cover_image,
                original_year=release.original_year,
                genres=release.genres,
                plays=len(played.plays),
                seconds=sum(hours),
                hour_seconds=tuple(hours),
                groove=units.text(groove.km),
                groove_km=groove.km,
            )
        )
    return stats


def _connections(read: CollectionRead) -> Response:
    ordered = in_order_of_release(read.releases)
    return answered(
        ConnectionsAnswer(
            releases=tuple(
                ConnectedRelease(
                    discogs_id=release.discogs_id,
                    title=release.title,
                    artist=release.artist,
                    original_year=release.original_year,
                )
                for release in ordered
            ),
            credits=tuple(
                CreditAnswer(name=credit.name, indexes=credit.indexes)
                for credit in shared_credits(ordered)
            ),
        )
    )


def _origins(config: Config, read: CollectionRead, history: History) -> Response:
    places = place_cache(config)
    played = sorted(
        read.releases,
        key=lambda release: (
            history.last_played(release.discogs_id) or datetime.min.replace(tzinfo=UTC)
        ),
        reverse=True,
    )
    known = [(release, origins_known(release, places)) for release in played]
    return answered(
        OriginsAnswer(
            home=config.home.location,
            releases=tuple(
                ReleaseOrigins(
                    discogs_id=release.discogs_id,
                    title=release.title,
                    artist=release.artist,
                    origins=origins,
                )
                for release, origins in known
                if origins
            ),
        )
    )


class _Traces:
    """The traces of the newest journals. A journal is megabytes, so one that
    has not changed is read once, and one at a time."""

    def __init__(self, config: Config):
        self._dir = config.journal.trace_dir
        self._reading = asyncio.Lock()
        self._kept: dict[tuple[Path, Version], Traced | None] = {}

    async def read(self) -> tuple[TraceAnswer, ...]:
        if self._dir is None:
            return ()
        async with self._reading:
            return await to_thread(self._read, self._dir)

    def _read(self, directory: Path) -> tuple[TraceAnswer, ...]:
        kept: dict[tuple[Path, Version], Traced | None] = {}
        traces: list[TraceAnswer] = []
        for path in sorted(directory.glob("*.jsonl"), reverse=True)[:_JOURNALS]:
            journal_version = version(path)
            if journal_version is None:
                # Pruned since it was listed.
                continue
            key = (path, journal_version)
            kept[key] = self._kept[key] if key in self._kept else traced(path)
            if (one := kept[key]) is not None:
                traces.append(_trace(one))
        self._kept = kept
        return tuple(traces)


_JOURNALS = 20


def _trace(one: Traced) -> TraceAnswer:
    return TraceAnswer(
        discogs_id=one.release.discogs_id,
        title=one.release.title,
        artist=one.release.artist,
        tracks=tuple(
            TraceTrack(position=track.position, title=track.title, line=line)
            for track, line in zip(one.tracks, one.lines, strict=True)
        ),
    )
