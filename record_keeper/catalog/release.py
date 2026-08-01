"""A release and its tracklist, as the collection holds them."""

from __future__ import annotations

from dataclasses import dataclass, field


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
    side: str  # letter parsed from the position, e.g. "A"
    index: int  # 1-based index within the whole tracklist
    title: str
    duration_ms: int | None = None  # None when Discogs leaves it blank


@dataclass(frozen=True)
class Release:
    """A Discogs release plus its parsed tracklist."""

    discogs_id: int
    title: str
    artist: str
    tracks: tuple[Track, ...] = field(default_factory=tuple)
    cover_image: str | None = None

    def tracks_on_side(self, side: str) -> list[Track]:
        return [t for t in self.tracks if t.side == side]

    def track_after(self, track: Track) -> Track | None:
        # ``index`` is 1-based and sequential across the tracklist.
        return next((t for t in self.tracks if t.index == track.index + 1), None)

    def ref(self, track: Track) -> TrackRef:
        return TrackRef(release_id=self.discogs_id, track_index=track.index)
