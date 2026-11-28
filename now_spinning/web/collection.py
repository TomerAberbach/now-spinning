from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..collection.reader import CollectionRead
from ..collection.release import RECORDED_AT, Release, Track
from ..history import History
from ..thread import to_thread
from .answers import answered, refused
from .install import Install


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
    personnel: tuple[PersonnelAnswer, ...]


class CompanyAnswer(BaseModel):
    discogs_id: int
    name: str
    role: str


class ReleaseAnswer(BaseModel):
    summary: ReleaseSummary
    year: int | None
    """The pressing's."""
    rating: int | None
    tracks: tuple[TrackAnswer, ...]
    companies: tuple[CompanyAnswer, ...]
    played_at: tuple[datetime, ...]
    """Oldest first."""


def collection_routes(install: Install) -> list[Route]:
    async def collection(_: Request) -> Response:
        read = await install.collection()
        history = await install.history()
        return await to_thread(_collection, read, history)

    async def release(request: Request) -> Response:
        read = await install.collection()
        found = next(
            (
                release
                for release in read.releases
                if str(release.discogs_id) == request.path_params["discogs_id"]
            ),
            None,
        )
        if found is None:
            return refused(404, "that record is not in the collection")
        return answered(_answer(found, await install.history() or History()))

    return [
        Route("/api/collection", collection),
        Route("/api/collection/{discogs_id}", release),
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


def _answer(release: Release, history: History) -> ReleaseAnswer:
    plays = history.plays.get(release.discogs_id)
    return ReleaseAnswer(
        summary=_summary(release, history),
        year=release.year,
        rating=release.rating,
        tracks=tuple(_track(track) for track in release.tracks),
        companies=tuple(
            CompanyAnswer(
                discogs_id=company.discogs_id, name=company.name, role=company.role
            )
            for company in release.companies
        ),
        played_at=() if plays is None else plays.at,
    )


def _track(track: Track) -> TrackAnswer:
    return TrackAnswer(
        position=track.position,
        side=track.side,
        title=track.title,
        duration_ms=track.duration_ms,
        artists=track.artists,
        personnel=tuple(
            PersonnelAnswer(
                name=person.name, role=person.role, uncredited=person.uncredited
            )
            for person in track.personnel
        ),
    )
