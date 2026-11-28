from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, tzinfo
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Route

from ..clock import utc_now
from ..collection.places import Place, PlaceCache, place_cache_path
from ..collection.reader import CollectionRead
from ..collection.release import Release
from ..config import Config
from ..history import History
from ..history.lines import ListenLine, PlaybackLine
from ..notify.eink.land import LAND_PATH
from ..stats.clock import seconds_by_hour, seconds_by_minute
from ..stats.credits import in_order_of_release, shared_credits
from ..stats.day_range import DayRange, local_day
from ..stats.decades import seconds_by_decade, seconds_by_year
from ..stats.genres import weekly_seconds
from ..stats.groove import groove_traced
from ..stats.listening import seconds_by_day
from ..stats.origins import Stage, making_companies, origins_of
from ..stats.plays import plays_of
from ..stats.trace import Traced, TraceLine, traced
from ..thread import to_thread
from ..units import Units
from .answers import answered, refused
from .install import Install


class RangeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first: date | None = None
    """None for the day the history began."""
    last: date | None = None
    """None for today."""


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


class OriginAnswer(BaseModel):
    company: str
    stages: tuple[Stage, ...]
    place: Place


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
    began, today = local_day(began_at, _ZONE), local_day(now, _ZONE)
    first = min(max(query.first or began, began), today)
    last = max(min(query.last or today, today), first)
    return DayRange(first, last)


_ZONE: tzinfo | None = None
"""The machine's own, as the panel's screens read days."""


def _stats(
    history: History, read: CollectionRead, days: DayRange, units: Units
) -> RangeStatsAnswer:
    releases = read.releases
    decades = seconds_by_decade(seconds_by_year(history, releases, days, _ZONE))
    genres = weekly_seconds(history, releases, days, _ZONE)
    groove = groove_traced(
        (
            playback
            for playback in history.playbacks
            if days.contains(playback.started_at, _ZONE)
        ),
        releases,
    )
    return RangeStatsAnswer(
        first=days.first_day,
        last=days.last_day,
        day_seconds=tuple(seconds_by_day(history, days, _ZONE)),
        hour_seconds=tuple(seconds_by_hour(seconds_by_minute(history, days, _ZONE))),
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
                _release_stats(history, releases, days, units),
                key=lambda one: (one.plays, one.seconds),
                reverse=True,
            )
        ),
    )


def _release_stats(
    history: History, releases: Sequence[Release], days: DayRange, units: Units
) -> list[ReleaseStats]:
    listens: dict[int, list[ListenLine]] = {}
    for listen in days.listens(history, _ZONE):
        if listen.release_id is not None:
            listens.setdefault(listen.release_id, []).append(listen)
    stats: list[ReleaseStats] = []
    playbacks: dict[int, list[PlaybackLine]] = {}
    for playback in history.playbacks:
        if playback.release_id is not None and days.contains(
            playback.started_at, _ZONE
        ):
            playbacks.setdefault(playback.release_id, []).append(playback)
    for played in plays_of(history, releases, days, _ZONE):
        release = played.release
        of_release = replace(
            history, listens=tuple(listens.get(release.discogs_id, ()))
        )
        groove = groove_traced(playbacks.get(release.discogs_id, ()), (release,))
        hours = seconds_by_hour(seconds_by_minute(of_release, days, _ZONE))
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
    credits = sorted(
        shared_credits(ordered), key=lambda one: (-len(one.indexes), one.name)
    )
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
                for credit in credits
            ),
        )
    )


def _origins(config: Config, read: CollectionRead, history: History) -> Response:
    places = PlaceCache(place_cache_path(config.cache_dir))
    played = sorted(
        read.releases,
        key=lambda release: (
            history.last_played(release.discogs_id) or datetime.min.replace(tzinfo=UTC)
        ),
        reverse=True,
    )
    known = [(release, _origins_of(release, places)) for release in played]
    home = config.home.location
    return answered(
        OriginsAnswer(
            home=None if home is None else Place(*home),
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


def _origins_of(release: Release, places: PlaceCache) -> tuple[OriginAnswer, ...]:
    known: Mapping[int, Place] = places.placed(
        company.discogs_id for company in making_companies(release)
    )
    return tuple(
        OriginAnswer(company=one.company, stages=one.stages, place=one.place)
        for one in origins_of(release, known)
    )


class _Traces:
    """The traces of the newest journals. A journal is megabytes, so one that
    has not changed is read once, and one at a time."""

    def __init__(self, config: Config):
        self._dir: Path | None = (
            config.journal.dir
            if config.journal.enabled and config.journal.levels
            else None
        )
        self._reading = asyncio.Lock()
        self._kept: dict[tuple[Path, int, int], Traced | None] = {}

    async def read(self) -> tuple[TraceAnswer, ...]:
        if self._dir is None:
            return ()
        async with self._reading:
            return await to_thread(self._read, self._dir)

    def _read(self, directory: Path) -> tuple[TraceAnswer, ...]:
        kept: dict[tuple[Path, int, int], Traced | None] = {}
        traces: list[TraceAnswer] = []
        for path in sorted(directory.glob("*.jsonl"), reverse=True)[:_JOURNALS]:
            try:
                status = path.stat()
            except OSError:
                # Pruned since it was listed.
                continue
            key = (path, status.st_size, status.st_mtime_ns)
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
