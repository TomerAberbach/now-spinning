"""What a sink receives.

The states in :mod:`record_keeper.events.turntable` are how the pipeline models
playback. These are what a sink receives. A sink handed `silence` followed by
`playing` at the same instant gets a track boundary in the vocabulary of the
level detector that found it, and has to derive the track change by diffing a
dict.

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
from typing import Any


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

    Not "a fingerprint came back": a playhead advancing locally onto the next
    track of a known tracklist determines it just as well, and is the common
    path at a boundary. ``now_playing["fingerprint_id"]`` tells the two apart:
    null when the tracklist supplied the track and no fingerprint confirmed it.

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
