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

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar


@dataclass(frozen=True)
class ReleaseInfo:
    """The record, as a sink names it."""

    discogs_id: int
    artist: str
    title: str
    cover_image: str | None


@dataclass(frozen=True)
class TrackInfo:
    """One track of the record, as a sink names it.

    ``side`` is empty for a tracklist numbered straight through rather than
    by side, and ``duration_ms`` None where the release publishes none and
    nothing has been observed.
    """

    side: str
    position: str
    index: int
    title: str
    duration_ms: int | None

    @property
    def number(self) -> str:
        """The position without its side letter, or the index where the
        tracklist has no side to strip. It must not stand in for a side the
        track never had."""
        return self.position.removeprefix(self.side) or (
            str(self.index) if self.index else ""
        )


@dataclass(frozen=True)
class NowPlayingSnapshot:
    """The resolved music context at one playhead moment.

    ``fingerprint_id`` is None when the tracklist, not a fingerprint,
    supplied the track. ``next_track`` is the track the tracklist says
    follows, on whichever side it is.
    """

    release: ReleaseInfo
    track: TrackInfo
    play_offset_ms: int
    fingerprint_id: str | None
    match_similarity: float | None
    next_track: TrackInfo | None

    def started_at(self, at: datetime) -> datetime:
        """When the track started, given that the snapshot was taken at ``at``.

        The offset is measured against the track, so subtracting it from the
        moment gives the track's start. Taking the moment itself would
        push every start later by however long the identification took.
        """
        return at - timedelta(milliseconds=self.play_offset_ms)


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
    arbitration, a collection that grew) can arrive at a different track than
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

    release: ReleaseInfo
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
class Lifted:
    """The needle came up with no side ended, as far as the tracklist can
    tell: a lift mid-side, or off a record nothing identified. There is
    nothing to add to it, and a sink shows nothing for it."""


@dataclass(frozen=True)
class SideEnded:
    """A side played out and the record has another to flip to.

    ``release_id`` and ``side`` are the record and the side that ended. A
    side ends only through the tracklist, so there is always one: a record
    nothing identified ends as :class:`Lifted`. ``fact`` is the sentence
    the ending is worth, where one was found. It is included in the ending
    rather than arriving as an event of its own, because it is part of what
    happened when the side finished and because every sink then has it
    without a sink having to produce events for the others.
    """

    release_id: int
    side: str
    fact: Fact | None = None


@dataclass(frozen=True)
class RecordEnded:
    """The side that played out was the record's last.

    Only the tracklist tells that from a side about to be flipped, and
    whoever suggests what to put on next wants the one and not the other.
    ``play_next`` is what to put on, where something was suggested, and
    ``release_id``, ``side`` and ``fact`` are as on :class:`SideEnded`.
    """

    release_id: int
    side: str
    fact: Fact | None = None
    play_next: Suggested | None = None


# What a playback ending was. One variant per ending the program has, each
# with only the fields that exist for it: a lift cannot hold a fact, and a
# suggestion cannot be on a side that will be flipped. A sink that reads
# the variant cannot mistake one for another, where reading "has a fact" as
# "the side ended" once drew the end of the side over a needle lifted
# mid-track.
Ending = Lifted | SideEnded | RecordEnded


@dataclass(frozen=True)
class PlaybackEnded(PlaybackEvent):
    """The needle lifted, or the side ran out and nothing followed.

    ``ending`` says which, and contains what there is to add. A record
    nothing identified ends as :class:`Lifted`, like ``TrackEnded.side_ended``
    is false for it, since neither can be concluded without a tracklist.
    """

    type: ClassVar[str] = "playback_ended"

    ending: Ending = Lifted()


class EventOutlet(ABC):
    """Where the events go once they are in this vocabulary.

    What the analysis reports to, and all it knows about the sinks: one
    coroutine per event, in the order the events happened. Implemented on
    the ``notify`` side, so the analysis depends on nothing there.
    """

    @abstractmethod
    async def dispatch(self, event: PlaybackEvent) -> None:
        """Take one event, to go out after every event handed in before it."""
        ...
