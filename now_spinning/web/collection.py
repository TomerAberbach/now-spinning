from __future__ import annotations

from collections import Counter
from datetime import datetime

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..collection.places import Place
from ..collection.reader import CollectionRead
from ..collection.release import RECORDED_AT, Release, Track
from ..config import Config
from ..history import History
from ..thread import to_thread
from .answers import answered, refused
from .install import Install
from .origins import OriginAnswer, home_of, origins_known, place_cache


class ReleaseSummary(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    cover_image: str | None
    original_year: int | None
    genres: tuple[str, ...]
    styles: tuple[str, ...]
    people: tuple[str, ...]
    """The personnel of its tracks, each once."""
    studios: tuple[str, ...]
    added_at: datetime | None
    plays: int
    last_played_at: datetime | None


class CollectionAnswer(BaseModel):
    fetched_at: datetime | None
    """None where no collection has been fetched."""
    history: bool
    """Whether plays are counted at all."""
    releases: tuple[ReleaseSummary, ...]


class PersonnelAnswer(BaseModel):
    name: str
    role: str
    uncredited: bool


class TrackAnswer(BaseModel):
    position: str
    side: str
    title: str
    duration_ms: int | None
    artists: tuple[str, ...]
    listens: int
    """How many the history holds, however short."""
    personnel: tuple[PersonnelAnswer, ...]


class CompanyAnswer(BaseModel):
    discogs_id: int
    name: str
    role: str


class FactAnswer(BaseModel):
    text: str
    told_at: datetime


class SuggestedAfterAnswer(BaseModel):
    title: str | None
    """The record it was suggested after, where the history names it."""
    at: datetime


class ReleaseAnswer(BaseModel):
    in_collection: bool
    """Where it has left, the history names it and the rest is unknown."""
    summary: ReleaseSummary
    year: int | None
    """The pressing's."""
    rating: int | None
    tracks: tuple[TrackAnswer, ...]
    companies: tuple[CompanyAnswer, ...]
    played_at: tuple[datetime, ...]
    """Oldest first."""
    facts: tuple[FactAnswer, ...]
    """Those told, newest first."""
    suggested: tuple[SuggestedAfterAnswer, ...]
    """Newest first."""
    origins: tuple[OriginAnswer, ...]
    home: Place | None


def collection_routes(config: Config, install: Install) -> list[Route]:
    async def collection(_: Request) -> Response:
        read = await install.collection()
        history = await install.history()
        return await to_thread(_collection, read, history)

    async def release(request: Request) -> Response:
        return await to_thread(
            _release,
            request.path_params["discogs_id"],
            await install.collection(),
            await install.history() or History(),
            config,
        )

    return [
        Route("/collection", collection),
        Route("/collection/{discogs_id}", release),
    ]


def _collection(read: CollectionRead, history: History | None) -> Response:
    return answered(
        CollectionAnswer(
            fetched_at=read.fetched_at,
            history=history is not None,
            releases=tuple(
                _summary(release, history or History()) for release in read.releases
            ),
        )
    )


def _summary(release: Release, history: History) -> ReleaseSummary:
    plays = history.plays.get(release.discogs_id)
    return ReleaseSummary(
        discogs_id=release.discogs_id,
        title=release.title,
        artist=release.artist,
        cover_image=release.cover_image,
        original_year=release.original_year,
        genres=release.genres,
        styles=release.styles,
        people=tuple(
            dict.fromkeys(
                person.name for track in release.tracks for person in track.personnel
            )
        ),
        studios=tuple(
            dict.fromkeys(company.name for company in release.made_by(RECORDED_AT))
        ),
        added_at=release.added_at,
        plays=0 if plays is None else plays.plays,
        last_played_at=None if plays is None else plays.last_at,
    )


def _release(
    discogs_id: str, read: CollectionRead, history: History, config: Config
) -> Response:
    owned = next(
        (release for release in read.releases if str(release.discogs_id) == discogs_id),
        None,
    )
    release = _left(discogs_id, history) if owned is None else owned
    if release is None:
        return refused(404, "neither the collection nor the history holds it")
    plays = history.plays.get(release.discogs_id)
    listens = Counter(
        listen.position
        for listen in history.listens
        if listen.release_id == release.discogs_id
    )
    return answered(
        ReleaseAnswer(
            in_collection=owned is not None,
            summary=_summary(release, history),
            year=release.year,
            rating=release.rating,
            tracks=tuple(
                _track(track, listens[track.position]) for track in release.tracks
            ),
            companies=tuple(
                CompanyAnswer(
                    discogs_id=company.discogs_id, name=company.name, role=company.role
                )
                for company in release.companies
            ),
            played_at=() if plays is None else plays.at,
            facts=tuple(
                FactAnswer(text=fact.text, told_at=fact.started_at)
                for fact in reversed(history.facts)
                if fact.release_id == release.discogs_id and fact.text is not None
            ),
            suggested=tuple(
                SuggestedAfterAnswer(
                    title=None if suggestion.after is None else suggestion.after.title,
                    at=suggestion.started_at,
                )
                for suggestion in reversed(history.suggestions)
                if suggestion.release_id == release.discogs_id
            ),
            origins=origins_known(release, place_cache(config)),
            home=home_of(config),
        )
    )


def _left(discogs_id: str, history: History) -> Release | None:
    """A release the history names and the collection no longer holds."""
    lines = (*history.playbacks, *history.listens, *history.suggestions)
    named = (
        line.release
        for line in lines
        if line.release is not None and str(line.release.discogs_id) == discogs_id
    )
    info = next(named, None)
    return None if info is None else Release(info.discogs_id, info.title, info.artist)


def _track(track: Track, listens: int) -> TrackAnswer:
    return TrackAnswer(
        position=track.position,
        side=track.side,
        title=track.title,
        duration_ms=track.duration_ms,
        artists=track.artists,
        listens=listens,
        personnel=tuple(
            PersonnelAnswer(
                name=person.name, role=person.role, uncredited=person.uncredited
            )
            for person in track.personnel
        ),
    )
