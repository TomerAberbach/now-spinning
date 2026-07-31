"""Core domain types shared across modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class State(StrEnum):
    """Playback states the turntable can be in.

    A ``StrEnum`` serializes to JSON and both compares against and emits the
    plain lowercase name used in webhook payloads.
    """

    IDLE = "idle"
    NEEDLE_DOWN = "needle_down"
    PLAYING = "playing"
    # Quiet during playback: between tracks, or after the side's last track.
    SILENCE = "silence"
    RUN_OUT_GROOVE = "run_out_groove"
    STOPPED = "stopped"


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


@dataclass
class NowPlaying:
    """The currently-resolved music context, tracked locally between IDs.

    The playhead is the single ``started_at`` anchor; offsets derive from it
    at read time, never stored (two copies could drift).
    """

    release: Release
    track: Track
    started_at: float  # *monotonic* moment the track began, not wall-clock
    match_score: float | None = None
    acrid: str | None = None
    # The track duration comes from ACR rather than Discogs. ACR may have
    # matched a different edit, so it arms the timing model but never advances
    # tracks locally.
    duration_seeded: bool = False

    def snapshot(self, *, play_offset_ms: int) -> dict[str, Any]:
        """A JSON-ready view for webhook payloads."""
        nxt = self.release.track_after(self.track)
        return {
            "artist": self.release.artist,
            "release_title": self.release.title,
            "discogs_release_id": self.release.discogs_id,
            "side": self.track.side,
            "track_position": self.track.position,
            "track_index": self.track.index,
            "track_title": self.track.title,
            "play_offset_ms": play_offset_ms,
            "duration_ms": self.track.duration_ms,
            "acrid": self.acrid,
            "match_score": self.match_score,
            "cover_image": self.release.cover_image,
            "next_track": (
                {
                    "side": nxt.side,
                    "track_position": nxt.position,
                    "track_index": nxt.index,
                    "track_title": nxt.title,
                    "duration_ms": nxt.duration_ms,
                }
                if nxt is not None
                else None
            ),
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


# -- what sinks receive --------------------------------------------------------
#
# The states above are how the pipeline models playback. These are what a
# sink receives. A sink handed `silence` followed by `playing` at the same instant
# gets a track boundary in the vocabulary of the level detector that found it,
# and has to derive the track change by diffing a dict.
#
# In an ordinary side each of these follows the one before it:
#
#     PlaybackStarted            the needle went down
#     TrackStarted               music, but nothing known about it yet
#     TrackIdentified            what the track is
#     TrackEnded                 a gap, or the run-out at the side's end
#     ... TrackStarted again, until ...
#     PlaybackEnded              the needle lifted, or the side ran out


@dataclass(frozen=True)
class PlaybackEvent:
    """Something worth reporting to a sink, at a wall-clock moment."""

    occurred_at: datetime

    @property
    def type(self) -> str:
        """The name a payload contains, e.g. ``track_started``."""
        name = type(self).__name__
        return "".join(
            f"_{c.lower()}" if c.isupper() and i else c.lower()
            for i, c in enumerate(name)
        )


@dataclass(frozen=True)
class PlaybackStarted(PlaybackEvent):
    """A needle went down. Nothing is known about what is on the platter."""


@dataclass(frozen=True)
class TrackStarted(PlaybackEvent):
    """A track began. Contains no context: at this point there is none."""


@dataclass(frozen=True)
class TrackIdentified(PlaybackEvent):
    """What the track is.

    Not "ACR answered": a playhead advancing locally onto the next track of a
    known tracklist determines it just as well, and is the common path at a
    boundary. ``now_playing["acrid"]`` tells the two apart: null when the
    tracklist supplied the track and no fingerprint confirmed it.

    ``corrects`` marks the only break in the ordinary sequence: a
    re-identification (a gapless segue caught by the overrun check, an
    arbitration, a collection that grew) can land on a different track than
    the one ``TrackStarted`` announced, with a start time in the past.
    """

    now_playing: dict[str, Any]
    corrects: bool = False


@dataclass(frozen=True)
class TrackEnded(PlaybackEvent):
    """A track ended: a confirmed gap, or the run-out at the side's end."""

    side_ended: bool = False


@dataclass(frozen=True)
class PlaybackEnded(PlaybackEvent):
    """The needle lifted, or the side ran out and nothing followed."""
