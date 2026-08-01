"""A release and its tracklist, as the collection holds them."""

from __future__ import annotations

from dataclasses import dataclass, field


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
