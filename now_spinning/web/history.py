from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..collection.reader import CollectionRead
from ..collection.release import Release
from ..history import History
from ..history.lines import SuggestionLine
from ..stats.day_range import local_day
from ..stats.timeline import TimelineSide, timeline
from ..thread import to_thread
from .answers import answered, refused
from .install import Install


class ListenAnswer(BaseModel):
    started_at: datetime
    day: date
    """It began on."""
    ended_at: datetime | None
    position: str | None
    title: str | None
    """None where nothing identified the track."""
    corrected: bool
    """A later identification named it or placed its start."""


class SuggestedAnswer(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    cover_image: str | None
    in_collection: bool


class SideAnswer(BaseModel):
    started_at: datetime
    ended_at: datetime | None
    """None while the side plays."""
    side: str | None
    discogs_id: int | None
    """None where nothing identified the record."""
    title: str | None
    artist: str | None
    cover_image: str | None
    ended_early: bool
    """The needle was lifted, or the process stopped, before the run-out."""
    past_midnight: bool
    """Whether it ended on a later day than it went on."""
    fact: str | None
    """What the side was told at its end."""
    suggested: SuggestedAnswer | None
    """What was suggested at its end."""
    listens: tuple[ListenAnswer, ...]


class DayAnswer(BaseModel):
    day: date
    sides: tuple[SideAnswer, ...]


class HistoryAnswer(BaseModel):
    history: bool
    """Whether the history is on."""
    days: tuple[DayAnswer, ...]
    """Newest first."""
    played_days: tuple[date, ...]
    """Every day with a side on it, newest first."""
    before: date | None
    """What to ask for the days before these with. None at the first day."""


def history_routes(install: Install) -> list[Route]:
    async def history(request: Request) -> Response:
        try:
            before = _before(request)
        except ValueError:
            return refused(400, "before is not a date")
        read_history = await install.history()
        if read_history is None:
            return answered(
                HistoryAnswer(history=False, days=(), played_days=(), before=None)
            )
        read = await install.collection()
        return await to_thread(_page, read_history, read, before)

    return [Route("/history", history)]


_DAYS = 14
"""In one answer."""


def _before(request: Request) -> date | None:
    before = request.query_params.get("before")
    return None if before is None else date.fromisoformat(before)


def _page(history: History, read: CollectionRead, before: date | None) -> Response:
    releases = {release.discogs_id: release for release in read.releases}
    every = timeline(history, None)
    days = [day for day in every if before is None or day.day < before]
    page = days[:_DAYS]
    return answered(
        HistoryAnswer(
            history=True,
            days=tuple(
                DayAnswer(
                    day=day.day,
                    sides=tuple(_side(side, releases) for side in day.sides),
                )
                for day in page
            ),
            played_days=tuple(day.day for day in every),
            before=page[-1].day if len(days) > len(page) else None,
        )
    )


def _side(side: TimelineSide, releases: Mapping[int, Release]) -> SideAnswer:
    owned = None if side.release_id is None else releases.get(side.release_id)
    # The history names a record that has since left the collection.
    release = side.release if owned is None else owned.info()
    return SideAnswer(
        started_at=side.started_at,
        ended_at=side.ended_at,
        side=side.side,
        discogs_id=side.release_id,
        title=None if release is None else release.title,
        artist=None if release is None else release.artist,
        cover_image=None if release is None else release.cover_image,
        ended_early=side.ended_early,
        past_midnight=side.ended_at is not None
        and local_day(side.started_at, None) != local_day(side.ended_at, None),
        fact=side.fact,
        suggested=_suggested(side.suggestion, releases),
        listens=tuple(
            ListenAnswer(
                started_at=listen.started_at,
                day=local_day(listen.started_at, None),
                ended_at=listen.ended_at,
                position=listen.position,
                title=listen.title,
                corrected=listen.corrected,
            )
            for listen in side.listens
        ),
    )


def _suggested(
    suggestion: SuggestionLine | None, releases: Mapping[int, Release]
) -> SuggestedAnswer | None:
    if suggestion is None:
        return None
    owned = releases.get(suggestion.release_id)
    release = suggestion.release if owned is None else owned.info()
    if release is None:
        return None
    return SuggestedAnswer(
        discogs_id=release.discogs_id,
        title=release.title,
        artist=release.artist,
        cover_image=release.cover_image,
        in_collection=owned is not None,
    )
