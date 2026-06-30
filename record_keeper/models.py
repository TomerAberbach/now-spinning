"""Core domain types shared across modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class State(StrEnum):
    """Playback states the turntable can be in.

    A ``StrEnum`` is JSON-serialisable and compares against / emits the plain
    lowercase name used in webhook payloads.
    """

    IDLE = "idle"
    NEEDLE_DOWN = "needle_down"
    PLAYING = "playing"
    INTER_TRACK_SILENCE = "inter_track_silence"
    RUN_OUT_GROOVE = "run_out_groove"
    STOPPED = "stopped"


@dataclass(frozen=True)
class Track:
    """A track on a release, normalised from a Discogs tracklist entry."""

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


@dataclass(frozen=True)
class Identification:
    """The parsed, relevant subset of an ACRCloud identify response."""

    title: str
    artist: str
    album: str | None
    acrid: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    score: float | None
    external: dict[str, str] = field(default_factory=dict)


@dataclass
class NowPlaying:
    """The currently-resolved music context, tracked locally between IDs."""

    release: Release
    track: Track
    play_offset_ms: int = 0
    match_score: float | None = None
    acrid: str | None = None
    external: dict[str, str] = field(default_factory=dict)

    def snapshot(self) -> dict:
        """A JSON-ready view for webhook payloads."""
        external = dict(self.external)
        external.setdefault(
            "discogs", f"https://www.discogs.com/release/{self.release.discogs_id}"
        )
        return {
            "artist": self.release.artist,
            "release_title": self.release.title,
            "discogs_release_id": self.release.discogs_id,
            "side": self.track.side,
            "track_position": self.track.position,
            "track_index": self.track.index,
            "track_title": self.track.title,
            "play_offset_ms": self.play_offset_ms,
            "duration_ms": self.track.duration_ms,
            "acrid": self.acrid,
            "match_score": self.match_score,
            "cover_image": self.release.cover_image,
            "external": external,
        }


@dataclass(frozen=True)
class Transition:
    """An accepted move between two states at a moment in time."""

    prev: State
    next: State
    at: datetime

    @staticmethod
    def now(prev: State, next: State) -> Transition:
        return Transition(prev=prev, next=next, at=datetime.now(UTC))
