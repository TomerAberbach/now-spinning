from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import ClassVar

SAME_PLAY = timedelta(hours=1)
"""Sides of one record going on within this of each other are one play. A flip takes a
minute. The same record put on again after dinner is a second play."""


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

    music_played_s: float = 0.0
    """How long the music had been playing, through a faint intro, by occurred_at."""

    @property
    def started_at(self) -> datetime:
        return self.occurred_at - timedelta(seconds=self.music_played_s)


@dataclass(frozen=True)
class ReleaseInfo:
    discogs_id: int
    artist: str | None
    """None where the release is credited to no one artist, as a compilation is."""
    title: str
    cover_image: str | None


def release_name(artist: str | None, title: str) -> str:
    """A release as text names it: its artist and its quoted title, or the
    title alone where no one artist is credited."""
    return credited(artist, f'"{title}"')


def credited(artist: str | None, text: str) -> str:
    """``text`` after the artist it is credited to, or alone where no one
    artist is credited."""
    return f"{artist} — {text}" if artist else text


@dataclass(frozen=True)
class TrackInfo:
    side: str
    """Empty for a tracklist numbered straight through."""
    position: str
    index: int
    title: str
    duration_ms: int | None
    """None where the release publishes none and nothing has been observed."""

    @property
    def number(self) -> str:
        number_on_side = _SIDE_LETTERS.sub("", self.position)
        return number_on_side or (str(self.index) if self.index else "")


# Discogs may join side letters with a slash, as in C/D1.
_SIDE_LETTERS = re.compile(r"^\s*[A-Za-z]+(?:/[A-Za-z]+)*")


@dataclass(frozen=True)
class NowPlayingSnapshot:
    release: ReleaseInfo
    track: TrackInfo
    play_offset_ms: int
    fingerprint_id: str | None
    """None where the tracklist, not a fingerprint, supplied the track."""
    title_similarity: float | None
    next_track: TrackInfo | None
    settled: bool = True
    """False while another record in the collection could equally be the one playing, so
    the snapshot names the likeliest."""

    def started_at(self, occurred_at: datetime) -> datetime:
        return occurred_at - timedelta(milliseconds=self.play_offset_ms)


@dataclass(frozen=True)
class TrackIdentified(PlaybackEvent):
    type: ClassVar[str] = "track_identified"

    now_playing: NowPlayingSnapshot
    corrects: bool = False
    """A re-identification landed on a different track than TrackStarted announced, with
    a start time in the past."""
    earlier_on_side: tuple[TrackInfo, ...] = ()
    """The tracks before this one on its side, in order."""


@dataclass(frozen=True)
class IdentifiedAs:
    """What the identifier named, where no release in the collection has it."""

    artist: str
    title: str
    duration_ms: int | None


@dataclass(frozen=True)
class TrackEnded(PlaybackEvent):
    type: ClassVar[str] = "track_ended"

    side_ended: bool = False
    record_ended: bool = False
    identified_as: IdentifiedAs | None = None
    """None where nothing was identified, or a release in the collection was."""


@dataclass(frozen=True)
class PlayedOut:
    """A side that played to its run-out."""

    release: ReleaseInfo
    side: str
    fact: Fact | None = None
    suggestion: SuggestedRelease | None = None
    """The record to put on after this one, for a sink that outlasts the flip."""
    settled: bool = True
    """False where the record named was the likeliest of several the playhead never told
    apart."""


@dataclass(frozen=True)
class SideEnded(PlayedOut): ...


@dataclass(frozen=True)
class RecordEnded(PlayedOut): ...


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
    started_at: datetime = field(kw_only=True)
    """When the playback began, which the ending's side went on at."""


class EventOutlet(ABC):
    @abstractmethod
    async def dispatch(self, event: PlaybackEvent) -> None:
        """Deliver ``event`` after every event handed in before it."""
