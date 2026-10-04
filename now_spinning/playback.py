from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar


def clock_text(ms: int) -> str:
    """A length the way a sleeve prints one: ``4:12``, or ``1:02:30`` past an
    hour."""
    seconds = max(0, round(ms / 1000))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@dataclass(frozen=True)
class PlaybackEvent:
    type: ClassVar[str]
    """Part of the wire format, so pinned per class rather than derived from the class
    name."""

    occurred_at: datetime


@dataclass(frozen=True)
class PlaybackStarted(PlaybackEvent):
    type: ClassVar[str] = "playback_started"


@dataclass(frozen=True)
class TrackStarted(PlaybackEvent):
    type: ClassVar[str] = "track_started"


@dataclass(frozen=True)
class ReleaseInfo:
    discogs_id: int
    artist: str
    title: str
    cover_image: str | None


@dataclass(frozen=True)
class TrackInfo:
    """``side`` is empty for a tracklist numbered straight through, and
    ``duration_ms`` None where the release publishes none and nothing has
    been observed."""

    side: str
    position: str
    index: int
    title: str
    duration_ms: int | None

    @property
    def number(self) -> str:
        return self.position.removeprefix(self.side) or (
            str(self.index) if self.index else ""
        )


@dataclass(frozen=True)
class NowPlayingSnapshot:
    """``fingerprint_id`` is None where the tracklist, not a fingerprint,
    supplied the track. ``settled`` is False while another record in the
    collection could equally be the one playing, so what follows names the
    likeliest."""

    release: ReleaseInfo
    track: TrackInfo
    play_offset_ms: int
    fingerprint_id: str | None
    match_similarity: float | None
    next_track: TrackInfo | None
    settled: bool = True

    def started_at(self, occurred_at: datetime) -> datetime:
        return occurred_at - timedelta(milliseconds=self.play_offset_ms)


@dataclass(frozen=True)
class TrackIdentified(PlaybackEvent):
    type: ClassVar[str] = "track_identified"

    now_playing: NowPlayingSnapshot
    corrects: bool = False
    """A re-identification landed on a different track than TrackStarted announced, with
    a start time in the past."""


@dataclass(frozen=True)
class TrackEnded(PlaybackEvent):
    type: ClassVar[str] = "track_ended"

    side_ended: bool = False


@dataclass(frozen=True)
class SideEnded:
    """``settled`` is False where the record named was the likeliest of
    several the playhead never told apart."""

    release_id: int
    side: str
    fact: Fact | None = None
    settled: bool = True


@dataclass(frozen=True)
class RecordEnded:
    """``settled`` is False where the record named was the likeliest of
    several the playhead never told apart."""

    release_id: int
    side: str
    fact: Fact | None = None
    suggestion: SuggestedRelease | None = None
    settled: bool = True


@dataclass(frozen=True)
class Lifted: ...


Ending = Lifted | SideEnded | RecordEnded


@dataclass(frozen=True)
class Fact:
    text: str
    shape: str
    group: str


@dataclass(frozen=True)
class SuggestedRelease:
    release: ReleaseInfo
    shared: tuple[str, ...]
    """What it has in common with the record that just played. Empty for one suggested
    on the history alone."""


@dataclass(frozen=True)
class PlaybackEnded(PlaybackEvent):
    type: ClassVar[str] = "playback_ended"

    ending: Ending = Lifted()


class EventOutlet(ABC):
    @abstractmethod
    async def dispatch(self, event: PlaybackEvent) -> None:
        """Deliver ``event`` after every event handed in before it."""
