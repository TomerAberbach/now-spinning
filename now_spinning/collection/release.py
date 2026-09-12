"""A release and its tracklist, as the collection holds them.

Also how one is written down and read back, in both shapes it takes on disk.
A journal or an example records a release in the shape ``as_entry`` writes,
which is a subset a person can scan. The collection cache records every
field, in the shape ``as_cached`` writes. Each codec is a pair kept beside
its inverse so a field added to one cannot be forgotten in the other, and
both are here rather than with whatever holds the file, because a release
recorded anywhere is still a release.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any

from ..files import as_array
from ..journal.entries import CollectionRelease

# A Discogs position is typically a side letter followed by a number ("A1",
# "B12"), but vinyl also uses bare numbers, dotted forms ("1-1"), and CD-style
# digits. The leading alphabetic part is the side, when there is one.
_SIDE_RE = re.compile(r"^([A-Za-z]+)")


def parse_side(position: str) -> str:
    """Return the side letter(s) of a position, or "" when absent."""
    match = _SIDE_RE.match(position.strip())
    return match.group(1).upper() if match else ""


@dataclass(frozen=True)
class TrackRef:
    """Which track of which release.

    What "where the needle is" comes down to once the release and the track
    themselves are beside the point: a tie-break preference, the track an
    overrun was already checked for, the one a verify already confirmed.
    """

    release_id: int
    track_index: int

    def successor(self) -> TrackRef:
        """The track after this one, on the same release."""
        return TrackRef(self.release_id, self.track_index + 1)


@dataclass(frozen=True)
class Credit:
    """Someone a release credits, and what for.

    ``role`` is Discogs' own free text, with any bracketed qualifier taken
    off it and kept in ``uncredited``. That qualifier is the one worth
    keeping: it marks a musician who played on the record and is named
    nowhere on the sleeve, which is a thing nobody holding the record can
    find out.
    """

    name: str
    role: str
    uncredited: bool = False


@dataclass(frozen=True)
class Company:
    """A business Discogs names in a release's making, and what it did.

    ``role`` is Discogs' ``entity_type_name``, a controlled vocabulary:
    "Pressed By", "Recorded At", "Mastered At", "Lacquer Cut At". The id is
    kept because a company has a page of its own, and that page is where an
    address is.
    """

    discogs_id: int
    name: str
    role: str


@dataclass(frozen=True)
class Track:
    """A track on a release, normalized from a Discogs tracklist entry."""

    position: str  # raw Discogs position, e.g. "A2"
    title: str
    duration_ms: int | None = None  # None when Discogs leaves it blank
    # Who Discogs credits this track to, where that is not the release's own
    # credit. Empty on a record by one artist, and filled in on exactly the
    # records where the release credit misleads: a soundtrack is credited to
    # its composer while each cue is credited to the singers on it, which is
    # who the identifier names.
    artists: tuple[str, ...] = ()
    # Who Discogs credits on this track alone: the players, and the writers.
    # Separate from ``artists``, which is who the track is *by*, because a
    # credit is what someone did and an artist is who the record is filed
    # under, and only the first can say "uncredited on the sleeve".
    credits: tuple[Credit, ...] = ()
    # 1-based index within the whole tracklist, numbered by the release the
    # track sits on. 0 until a release places it, because which track this is
    # is a fact about the tracklist rather than about the track.
    index: int = 0
    # Read off the position rather than stored beside it: two copies of the
    # same fact drift, and a hand-built example drifts them silently.
    side: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", parse_side(self.position))


@dataclass(frozen=True)
class Release:
    """A Discogs release plus its parsed tracklist."""

    discogs_id: int
    title: str
    artist: str
    tracks: tuple[Track, ...] = field(default_factory=tuple)
    cover_image: str | None = None
    # How Discogs files the record. ``genres`` is a controlled vocabulary of
    # about fifteen values (Rock, Jazz, Electronic), so most of a collection
    # shares one. ``styles`` is the finer list (Post-Punk, Modal, Ambient),
    # which is what separates two records inside a genre. Both are absent on
    # a release nobody has filled them in on, which is common on classical
    # pressings.
    genres: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    # When the record entered the collection, in UTC, as an ISO 8601 string.
    # UTC because Discogs answers in whatever offset the owner was in, and
    # two such strings sort by their digits rather than by their moments.
    date_added: str | None = None
    # What the owner rated the record, 1 to 5, or None where nobody rated it.
    rating: int | None = None
    # When this pressing was made. Not when the record was made: half a
    # shelf of reissues dates from the last ten years whatever is on them,
    # and a 2023 pressing of a 1956 session answers 2023 here.
    year: int | None = None
    # When the recording itself came out, off the master release Discogs
    # groups every pressing of it under. None where Discogs groups this one
    # under no master, or dates the master no more precisely than the
    # pressing.
    original_year: int | None = None
    # Where this pressing was made, as Discogs files it: a country name.
    country: str | None = None
    # Who made the record, beyond the act: the plants, studios and people
    # the release names.
    companies: tuple[Company, ...] = ()
    credits: tuple[Credit, ...] = ()

    @property
    def added_at(self) -> datetime | None:
        """When the record entered the collection, where the date parses."""
        if self.date_added is None:
            return None
        try:
            return datetime.fromisoformat(self.date_added)
        except ValueError:
            return None

    @property
    def sides(self) -> tuple[str, ...]:
        """The sides the tracklist names, in tracklist order."""
        return tuple(dict.fromkeys(track.side for track in self.tracks))

    def made_by(self, role: str) -> tuple[Company, ...]:
        """Every company credited in this role, in the order Discogs lists."""
        return tuple(c for c in self.companies if c.role == role)

    def __post_init__(self) -> None:
        # ``index`` is the identity of a track, and the timing model steps
        # through a side by adding one to it. Numbered here, from the
        # tracklist's own order, so that assumption cannot come apart in a
        # release someone built by hand.
        object.__setattr__(
            self,
            "tracks",
            tuple(replace(t, index=n) for n, t in enumerate(self.tracks, start=1)),
        )

    def tracks_on_side(self, side: str) -> list[Track]:
        return [t for t in self.tracks if t.side == side]

    def track_after(self, track: Track) -> Track | None:
        # ``index`` is 1-based and sequential across the tracklist.
        return next((t for t in self.tracks if t.index == track.index + 1), None)

    def ref(self, track: Track) -> TrackRef:
        return TrackRef(release_id=self.discogs_id, track_index=track.index)


def by_id(releases: Iterable[Release], release_id: int) -> Release | None:
    """The release with this Discogs id, where the shelf holds it."""
    return next((r for r in releases if r.discogs_id == release_id), None)


def _track_fields(track: Track) -> dict[str, Any]:
    """The fields of a track both codecs write."""
    return {
        "position": track.position,
        "title": track.title,
        "duration_ms": track.duration_ms,
        "artists": list(track.artists),
    }


def _track_from(fields: dict[str, Any], *, credits: tuple[Credit, ...] = ()) -> Track:
    """The track those fields describe: the inverse of :func:`_track_fields`."""
    return Track(
        position=fields["position"],
        title=fields["title"],
        duration_ms=fields["duration_ms"],
        artists=tuple(fields.get("artists") or ()),
        credits=credits,
    )


def as_entry(release: Release) -> dict[str, Any]:
    """A release as plain JSON-shaped data, tracklist and all."""
    return {
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
        # Position, side and index first, for a person scanning the file. The
        # position key keeps its place when the fields are merged over it.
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
    """The release such an entry describes.

    The inverse of :func:`as_entry`, kept beside it so a field added to one
    cannot be forgotten in the other. ``side`` is read back for a human
    scanning the file; a ``Track`` derives its own.
    """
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
    """The release a ``collection.release`` entry describes."""
    return from_entry(asdict(entry))


def as_cached(release: Release) -> dict[str, Any]:
    """A release as the collection cache stores it: every field, JSON-shaped.

    ``index`` and ``side`` are written with each track, for a person reading
    the file. A ``Track`` derives its own and a ``Release`` numbers its own,
    so neither is read back.
    """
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
    """The release a cache entry describes: the inverse of :func:`as_cached`.

    A field the entry lacks is its default, so a cache written before the
    field existed still loads rather than costing a whole collection fetch.
    """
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
