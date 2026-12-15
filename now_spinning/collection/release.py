from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from itertools import pairwise
from typing import Any

from ..files import as_array, as_object, moment
from ..journal.entries import CollectionRelease
from ..journal.reader import Line
from ..playback import ReleaseInfo, TrackInfo, release_name
from .work import WorkFacts


@dataclass(frozen=True)
class Personnel:
    name: str
    role: str
    uncredited: bool = False
    """Marks a musician the sleeve does not name."""


_SIDE_RE = re.compile(r"^([A-Za-z]+)")


@dataclass(frozen=True)
class Track:
    position: str
    title: str
    duration_ms: int | None = None
    artists: tuple[str, ...] = ()
    """Who Discogs credits the track to where that differs from the release's credit,
    and empty otherwise."""
    personnel: tuple[Personnel, ...] = ()
    index: int = 0
    """1-based across the whole tracklist, and 0 until a release numbers it."""
    work: WorkFacts | None = None
    """What is filed under the title, laid over the tracklist like an observed duration
    and None until something is."""
    duration_learned: bool = False
    """Marks a duration lent by a pressing filed elsewhere, which may be another
    edit's."""
    side: str = field(init=False)
    """The position's letters. In a release, a position with none is on the side of the
    track before it."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", parse_side(self.position))

    def info(self, duration_ms: int | None) -> TrackInfo:
        """``duration_ms`` may come from outside the tracklist."""
        return TrackInfo(
            side=self.side,
            position=self.position,
            index=self.index,
            title=self.title,
            duration_ms=duration_ms,
        )


@dataclass(frozen=True)
class Company:
    discogs_id: int
    name: str
    role: str
    """Discogs's entity_type_name: "Pressed By", "Recorded At", "Mastered At"."""


PRESSED_BY = "Pressed By"
RECORDED_AT = "Recorded At"


@dataclass(frozen=True)
class VinylFormat:
    """One entry of a release's vinyl as Discogs lists it: a number of
    records of one size and speed."""

    sides: int
    diameter_in: int | None = None
    """None where Discogs lists no size, as for most records it describes as "LP"."""
    rpm: float | None = None
    """None where Discogs lists no speed."""


@dataclass(frozen=True)
class TrackRef:
    release_id: int
    track_index: int

    def successor(self) -> TrackRef:
        return TrackRef(self.release_id, self.track_index + 1)


@dataclass(frozen=True)
class Release:
    discogs_id: int
    title: str
    artist: str | None
    """None where the release is credited to no one artist, as a compilation is."""
    tracks: tuple[Track, ...] = field(default_factory=tuple)
    cover_image: str | None = None
    genres: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    date_added: str | None = None
    """ISO 8601 in UTC."""
    rating: int | None = None
    year: int | None = None
    """The pressing's."""
    original_year: int | None = None
    """The year the master was first released, or the pressing's year where
    Discogs groups it under no master. None where Discogs leaves it undated."""
    companies: tuple[Company, ...] = ()
    master_id: int | None = None
    """The master Discogs groups this pressing and its other pressings under, and
    None for a release it groups under none."""
    formats: tuple[VinylFormat, ...] = ()
    """In the order Discogs lists them, which is the order of the sides."""

    @property
    def added_at(self) -> datetime | None:
        return moment(self.date_added)

    def info(self) -> ReleaseInfo:
        return ReleaseInfo(
            discogs_id=self.discogs_id,
            artist=self.artist,
            title=self.title,
            cover_image=self.cover_image,
        )

    @property
    def name(self) -> str:
        return release_name(self.artist, self.title)

    def credit(self, track: Track) -> str | None:
        """Who the track is credited to: its own credit where Discogs lists
        one, and the release's otherwise."""
        return ", ".join(track.artists) if track.artists else self.artist

    def same_master(self, other: Release) -> bool:
        """Whether ``other`` is this release or another pressing under its master."""
        if self.master_id is not None and self.master_id == other.master_id:
            return True
        return self.discogs_id == other.discogs_id

    @property
    def sides(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(track.side for track in self.tracks))

    @property
    def tags(self) -> tuple[str, ...]:
        """Its genres, then its styles."""
        return tuple(dict.fromkeys((*self.genres, *self.styles)))

    @property
    def duration_ms(self) -> int | None:
        """The tracklist's, and None where a track's duration is unknown."""
        return _total_ms(self.tracks)

    def side_duration_ms(self, side: str) -> int | None:
        """None where a track's duration is unknown."""
        return _total_ms(self.tracks_on_side(side))

    def made_by(self, role: str) -> tuple[Company, ...]:
        return tuple(company for company in self.companies if company.role == role)

    def __post_init__(self) -> None:
        # Renumbered here, so a hand-built release cannot leave a gap the
        # timing model steps across.
        tracks = tuple(
            replace(track, index=index)
            for index, track in enumerate(self.tracks, start=1)
        )
        for before, track in pairwise(tracks):
            if not track.side:
                object.__setattr__(track, "side", before.side)
        object.__setattr__(self, "tracks", tracks)

    def tracks_on_side(self, side: str) -> list[Track]:
        return [track for track in self.tracks if track.side == side]

    def track_at(self, position: str) -> Track | None:
        return next(
            (track for track in self.tracks if track.position == position), None
        )

    def track_after(self, track: Track) -> Track | None:
        # ``index`` is 1-based, so it is the successor's position in ``tracks``.
        return self.tracks[track.index] if 0 <= track.index < len(self.tracks) else None

    def next_on_side(self, track: Track) -> Track | None:
        """The track after ``track``, and None where ``track`` is the last
        before the tracklist turns to another side or ends."""
        next_track = self.track_after(track)
        if next_track is None or next_track.side != track.side:
            return None
        return next_track

    def earlier_on_side(self, track: Track) -> tuple[Track, ...]:
        return tuple(
            earlier
            for earlier in self.tracks_on_side(track.side)
            if earlier.index < track.index
        )

    def track_ref(self, track: Track) -> TrackRef:
        return TrackRef(release_id=self.discogs_id, track_index=track.index)

    def format_of(self, side: str) -> VinylFormat | None:
        """The format ``side`` is pressed in, counting the sides in tracklist
        order across the formats in turn. A side past the sides the formats
        count is the last format's, and None where the release lists no
        format or no such side."""
        sides = self.sides
        if not self.formats or side not in sides:
            return None
        at = sides.index(side)
        for vinyl_format in self.formats:
            if at < vinyl_format.sides:
                return vinyl_format
            at -= vinyl_format.sides
        return self.formats[-1]


def _total_ms(tracks: Sequence[Track]) -> int | None:
    durations = [track.duration_ms for track in tracks]
    known = [duration for duration in durations if duration is not None]
    return sum(known) if known and len(known) == len(durations) else None


def releases_in(lines: Iterable[Line]) -> dict[int, Release]:
    """Every release a journal's lines list, by ID, each as its latest entry
    lists it, in the order of each release's latest entry."""
    releases_by_id: dict[int, Release] = {}
    for line in lines:
        if isinstance(line.entry, CollectionRelease):
            release = release_of(line.entry)
            releases_by_id.pop(release.discogs_id, None)
            releases_by_id[release.discogs_id] = release
    return releases_by_id


def release_of(entry: CollectionRelease) -> Release:
    return from_cached({**asdict(entry), "tracks": entry.tracklist})


def from_cached(cached: dict[str, Any]) -> Release:
    """A field the entry lacks is its default, so a cache written before the
    field existed still loads."""
    return Release(
        discogs_id=cached["discogs_id"],
        title=cached["title"],
        artist=cached["artist"],
        tracks=tuple(_track_from(cached_track) for cached_track in cached["tracks"]),
        cover_image=cached.get("cover_image"),
        genres=tuple(cached.get("genres") or ()),
        styles=tuple(cached.get("styles") or ()),
        date_added=cached.get("date_added"),
        rating=cached.get("rating"),
        year=cached.get("year"),
        original_year=cached.get("original_year"),
        companies=tuple(
            Company(
                discogs_id=cached_company["discogs_id"],
                name=cached_company["name"],
                role=cached_company["role"],
            )
            for cached_company in as_array(cached.get("companies"))
        ),
        master_id=cached.get("master_id"),
        formats=tuple(
            VinylFormat(
                sides=cached_format["sides"],
                diameter_in=cached_format.get("diameter_in"),
                rpm=cached_format.get("rpm"),
            )
            for cached_format in as_array(cached.get("formats"))
        ),
    )


def parse_side(position: str) -> str:
    side_match = _SIDE_RE.match(position.strip())
    return side_match.group(1).upper() if side_match else ""


def _track_from(fields: dict[str, Any]) -> Track:
    work = fields.get("work")
    return Track(
        position=fields["position"],
        title=fields["title"],
        duration_ms=fields["duration_ms"],
        artists=tuple(fields.get("artists") or ()),
        personnel=_personnel_from_cached(fields.get("personnel")),
        work=WorkFacts.from_document(as_object(work)) if work else None,
        duration_learned=bool(fields.get("duration_learned")),
    )


def _personnel_from_cached(listed: Any) -> tuple[Personnel, ...]:
    return tuple(
        Personnel(
            name=cached_person["name"],
            role=cached_person["role"],
            uncredited=cached_person.get("uncredited", False),
        )
        for cached_person in as_array(listed)
    )


def by_id(releases: Iterable[Release], release_id: int) -> Release | None:
    return next(
        (release for release in releases if release.discogs_id == release_id), None
    )


def as_entry(release: Release) -> CollectionRelease:
    return CollectionRelease(
        discogs_id=release.discogs_id,
        artist=release.artist,
        title=release.title,
        tracklist=tuple(_track_entry(track) for track in release.tracks),
        cover_image=release.cover_image,
        genres=release.genres,
        styles=release.styles,
        date_added=release.date_added,
        rating=release.rating,
    )


def _track_entry(track: Track) -> dict[str, Any]:
    return {
        "position": track.position,
        "side": track.side,
        "index": track.index,
        "title": track.title,
        "duration_ms": track.duration_ms,
        "artists": list(track.artists),
        # What was learned about a track's work is in force like an overlaid
        # duration, so the entry records it, and only where there is any.
        **({"work": track.work.as_document()} if track.work else {}),
        **({"duration_learned": True} if track.duration_learned else {}),
    }


def as_cached(release: Release) -> dict[str, Any]:
    return {
        "discogs_id": release.discogs_id,
        "title": release.title,
        "artist": release.artist,
        "tracks": [
            {
                "position": track.position,
                "title": track.title,
                "duration_ms": track.duration_ms,
                "artists": list(track.artists),
                "personnel": [asdict(person) for person in track.personnel],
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
        "companies": [asdict(company) for company in release.companies],
        "master_id": release.master_id,
        "formats": [asdict(vinyl_format) for vinyl_format in release.formats],
    }
