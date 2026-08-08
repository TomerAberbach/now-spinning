"""A release and its tracklist, as the collection holds them.

Also how one is written down and read back — a release recorded in a journal
or an example is still a release, and knowing the shape it takes on disk is
this module's business rather than that of whatever holds the file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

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
class Track:
    """A track on a release, normalized from a Discogs tracklist entry."""

    position: str  # raw Discogs position, e.g. "A2"
    index: int  # 1-based index within the whole tracklist
    title: str
    duration_ms: int | None = None  # None when Discogs leaves it blank
    # Who Discogs credits this track to, where that is not the release's own
    # credit. Empty on a record by one artist, and filled in on exactly the
    # records where the release credit misleads: a soundtrack is credited to
    # its composer while each cue is credited to the singers on it, which is
    # who the identifier names.
    artists: tuple[str, ...] = ()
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


def as_entry(release: Release) -> dict[str, Any]:
    """A release as plain JSON-shaped data, tracklist and all."""
    return {
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
        "tracklist": tuple(
            {
                "position": track.position,
                "side": track.side,
                "index": track.index,
                "title": track.title,
                "duration_ms": track.duration_ms,
                "artists": list(track.artists),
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
    tracklist: list[dict[str, Any]] = list(entry["tracklist"])
    return Release(
        discogs_id=entry["discogs_id"],
        title=entry["title"],
        artist=entry["artist"],
        tracks=tuple(
            Track(
                position=track["position"],
                index=track["index"],
                title=track["title"],
                duration_ms=track["duration_ms"],
                artists=tuple(track.get("artists") or ()),
            )
            for track in tracklist
        ),
        cover_image=entry.get("cover_image"),
        genres=tuple(entry.get("genres") or ()),
        styles=tuple(entry.get("styles") or ()),
        date_added=entry.get("date_added"),
        rating=entry.get("rating"),
    )
