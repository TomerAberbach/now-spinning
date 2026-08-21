"""What a sink receives.

The states in :mod:`now_spinning.analyze.turntable` are how the pipeline
models playback. These are what a sink receives. A sink handed `silence`
followed by `playing` at the same instant gets a track boundary in the
vocabulary of the level detector that found it, and has to derive the track
change by diffing a dict.

This sits above both packages rather than inside either, because it is the
vocabulary they agree on: ``analyze`` produces these and ``notify`` consumes
them, and neither owns the contract. Nothing here imports anything of ours,
which is what lets both sides depend on it.

In an ordinary side each of these follows the one before it::

    PlaybackStarted            the needle went down
    TrackStarted               music, but nothing known about it yet
    TrackIdentified            what the track is
    TrackEnded                 a gap, or the run-out at the side's end
    ... TrackStarted again, until ...
    PlaybackEnded              the needle lifted, or the side ran out
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar


@dataclass(frozen=True)
class UpNext:
    """The track the tracklist says follows the current one."""

    side: str
    track_position: str
    track_index: int
    track_title: str
    duration_ms: int | None


@dataclass(frozen=True)
class NowPlayingSnapshot:
    """The resolved music context at one playhead moment.

    ``fingerprint_id`` is None when the tracklist, not a fingerprint,
    supplied the track.
    """

    artist: str
    release_title: str
    discogs_release_id: int
    side: str
    track_position: str
    track_index: int
    track_title: str
    play_offset_ms: int
    duration_ms: int | None
    fingerprint_id: str | None
    match_similarity: float | None
    cover_image: str | None
    next_track: UpNext | None


@dataclass(frozen=True)
class PlaybackEvent:
    """Something worth reporting to a sink, at a wall-clock moment.

    ``type`` is the name a payload contains, e.g. ``track_started``. It is
    part of the wire format, so it is pinned per class rather than derived
    from the class's name.
    """

    type: ClassVar[str]

    occurred_at: datetime


@dataclass(frozen=True)
class PlaybackStarted(PlaybackEvent):
    """A needle went down. Nothing is known about what is on the platter."""

    type: ClassVar[str] = "playback_started"


@dataclass(frozen=True)
class TrackStarted(PlaybackEvent):
    """A track began. Contains no context: at this point there is none."""

    type: ClassVar[str] = "track_started"


@dataclass(frozen=True)
class TrackIdentified(PlaybackEvent):
    """What the track is.

    Not "a fingerprint came back": a playhead advancing locally onto the next
    track of a known tracklist determines it just as well, and is the common
    path at a boundary. ``now_playing.fingerprint_id`` tells the two apart:
    None when the tracklist supplied the track and no fingerprint confirmed it.

    ``corrects`` marks the only break in the ordinary sequence: a
    re-identification (a segue caught by the overrun check, an
    arbitration, a collection that grew) can land on a different track than
    the one ``TrackStarted`` announced, with a start time in the past.
    """

    type: ClassVar[str] = "track_identified"

    now_playing: NowPlayingSnapshot
    corrects: bool = False


@dataclass(frozen=True)
class TrackEnded(PlaybackEvent):
    """A track ended: a confirmed gap, or the run-out at the side's end."""

    type: ClassVar[str] = "track_ended"

    side_ended: bool = False


@dataclass(frozen=True)
class Suggested:
    """A record to put on next, and why it was put forward.

    ``shared`` is what it has in common with the record that just played,
    and is empty for one suggested on the history alone.
    """

    artist: str
    title: str
    discogs_release_id: int
    cover_image: str | None
    shared: tuple[str, ...]


@dataclass(frozen=True)
class Fact:
    """One sentence about the record, for the side that just ended.

    ``shape`` names the rule that wrote it and ``group`` what it is about,
    so a sink can tell one kind from another without parsing the sentence.
    """

    text: str
    shape: str
    group: str


@dataclass(frozen=True)
class PlaybackEnded(PlaybackEvent):
    """The needle lifted, or the side ran out and nothing followed.

    ``record_ended`` marks the ending that was the whole record's: the side
    that played out was its last. Only the tracklist tells that from a side
    A that will be flipped, and whoever suggests what to put on next wants
    the one and not the other. False for a record nothing identified, like
    ``TrackEnded.side_ended``, since neither can be concluded without a
    tracklist.

    ``play_next`` is what to put on, where a record ended and something was
    suggested. It rides on the ending rather than arriving as an event of
    its own, because it is part of what happened when the record finished
    and because every sink then has it without a sink having to produce
    events for the others.

    ``fact`` is the sentence this side ending is worth, and rides here for
    the same reason. Unlike ``play_next`` it is offered on every side ending
    rather than on the record's last, since a side that will be flipped is
    the one with a side still to come to say something about. A needle
    lifted mid-side ends no side and carries none.
    """

    type: ClassVar[str] = "playback_ended"

    record_ended: bool = False
    play_next: Suggested | None = None
    fact: Fact | None = None
