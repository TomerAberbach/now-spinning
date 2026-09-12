from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any

from ..files import as_array
from ..journal.entries import CollectionRelease

_SIDE_RE = re.compile(r"^([A-Za-z]+)")


def parse_side(position: str) -> str:
    match = _SIDE_RE.match(position.strip())
    return match.group(1).upper() if match else ""


@dataclass(frozen=True)
class TrackRef:
    release_id: int
    track_index: int

    def successor(self) -> TrackRef:
        return TrackRef(self.release_id, self.track_index + 1)


@dataclass(frozen=True)
class Credit:
    """``uncredited`` marks a musician the sleeve does not name."""

    name: str
    role: str
    uncredited: bool = False


@dataclass(frozen=True)
class Company:
    """``role`` is Discogs's ``entity_type_name``: "Pressed By", "Recorded
    At", "Mastered At"."""

    discogs_id: int
    name: str
    role: str


@dataclass(frozen=True)
class Track:
    """``artists`` is who Discogs credits the track to where that differs from
    the release's credit, and empty otherwise. ``index`` is 1-based across the
    whole tracklist, and 0 until a release numbers it."""

    position: str
    title: str
    duration_ms: int | None = None
    artists: tuple[str, ...] = ()
    credits: tuple[Credit, ...] = ()
    index: int = 0
    side: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", parse_side(self.position))


@dataclass(frozen=True)
class Release:
    """``date_added`` is ISO 8601 in UTC. ``year`` is the pressing's, and
    ``original_year`` the recording's, where Discogs dates the master and it
    differs from the pressing."""

    discogs_id: int
    title: str
    artist: str
    tracks: tuple[Track, ...] = field(default_factory=tuple)
    cover_image: str | None = None
    genres: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    date_added: str | None = None
    rating: int | None = None
    year: int | None = None
    original_year: int | None = None
    country: str | None = None
    companies: tuple[Company, ...] = ()
    credits: tuple[Credit, ...] = ()

    @property
    def added_at(self) -> datetime | None:
        if self.date_added is None:
            return None
        try:
            return datetime.fromisoformat(self.date_added)
        except ValueError:
            return None

    @property
    def sides(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(track.side for track in self.tracks))

    def made_by(self, role: str) -> tuple[Company, ...]:
        return tuple(c for c in self.companies if c.role == role)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "tracks",
            # Renumbered here, so a hand-built release cannot leave a gap the
            # timing model steps across.
            tuple(replace(t, index=n) for n, t in enumerate(self.tracks, start=1)),
        )

    def tracks_on_side(self, side: str) -> list[Track]:
        return [t for t in self.tracks if t.side == side]

    def track_after(self, track: Track) -> Track | None:
        return next((t for t in self.tracks if t.index == track.index + 1), None)

    def ref(self, track: Track) -> TrackRef:
        return TrackRef(release_id=self.discogs_id, track_index=track.index)


def by_id(releases: Iterable[Release], release_id: int) -> Release | None:
    return next((r for r in releases if r.discogs_id == release_id), None)


def _track_fields(track: Track) -> dict[str, Any]:
    return {
        "position": track.position,
        "title": track.title,
        "duration_ms": track.duration_ms,
        "artists": list(track.artists),
    }


def _track_from(fields: dict[str, Any], *, credits: tuple[Credit, ...] = ()) -> Track:
    return Track(
        position=fields["position"],
        title=fields["title"],
        duration_ms=fields["duration_ms"],
        artists=tuple(fields.get("artists") or ()),
        credits=credits,
    )


def as_entry(release: Release) -> dict[str, Any]:
    return {
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
        "tracklist": tuple(
            {
                "position": track.position,
                "side": track.side,
                "index": track.index,
                **_track_fields(track),
            }
            for track in release.tracks
        ),
        "cover_image": release.cover_image,
        "genres": release.genres,
        "styles": release.styles,
        "date_added": release.date_added,
        "rating": release.rating,
    }


def from_entry(entry: dict[str, Any]) -> Release:
    return Release(
        discogs_id=entry["discogs_id"],
        title=entry["title"],
        artist=entry["artist"],
        tracks=tuple(_track_from(track) for track in entry["tracklist"]),
        cover_image=entry.get("cover_image"),
        genres=tuple(entry.get("genres") or ()),
        styles=tuple(entry.get("styles") or ()),
        date_added=entry.get("date_added"),
        rating=entry.get("rating"),
    )


def release_of(entry: CollectionRelease) -> Release:
    return from_entry(asdict(entry))


def as_cached(release: Release) -> dict[str, Any]:
    return {
        "discogs_id": release.discogs_id,
        "title": release.title,
        "artist": release.artist,
        "tracks": [
            {
                **_track_fields(track),
                "credits": [asdict(credit) for credit in track.credits],
                "index": track.index,
                "side": track.side,
            }
            for track in release.tracks
        ],
        "cover_image": release.cover_image,
        "genres": list(release.genres),
        "styles": list(release.styles),
        "date_added": release.date_added,
        "rating": release.rating,
        "year": release.year,
        "original_year": release.original_year,
        "country": release.country,
        "companies": [asdict(company) for company in release.companies],
        "credits": [asdict(credit) for credit in release.credits],
    }


def _credits_from_cached(listed: Any) -> tuple[Credit, ...]:
    return tuple(
        Credit(name=c["name"], role=c["role"], uncredited=c.get("uncredited", False))
        for c in as_array(listed)
    )


def from_cached(data: dict[str, Any]) -> Release:
    """A field the entry lacks is its default, so a cache written before the
    field existed still loads."""
    tracks = tuple(
        _track_from(t, credits=_credits_from_cached(t.get("credits")))
        for t in data["tracks"]
    )
    return Release(
        discogs_id=data["discogs_id"],
        title=data["title"],
        artist=data["artist"],
        tracks=tracks,
        cover_image=data.get("cover_image"),
        genres=tuple(data.get("genres") or ()),
        styles=tuple(data.get("styles") or ()),
        date_added=data.get("date_added"),
        rating=data.get("rating"),
        year=data.get("year"),
        original_year=data.get("original_year"),
        country=data.get("country"),
        companies=tuple(
            Company(discogs_id=c["discogs_id"], name=c["name"], role=c["role"])
            for c in as_array(data.get("companies"))
        ),
        credits=_credits_from_cached(data.get("credits")),
    )
