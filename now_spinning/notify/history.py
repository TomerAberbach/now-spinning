"""Writing the listening history: one line per track played.

An :class:`~now_spinning.notify.sinks.EventSink` that writes what was
listened to, in the archive the analytics read (see docs/history.md). The
journals record how a session was decided and are pruned within weeks. The
history records what was listened to and is never pruned.

A sink receives one event at a time, so a listen spans several: it opens on
``TrackStarted``, takes its identity from the ``TrackIdentified`` that
follows, and is written when ``TrackEnded`` closes it. A track still open when
the process stops is written too, so a restart mid-side keeps the track it
interrupted.

The assembling and the writing are two objects. :class:`Ledger` follows the
events and answers each with the lines it settles, and it touches no file, so
what a sequence of events comes to can be checked without a directory.
:class:`HistorySink` hands those writes to a thread, because each one ends in
an fsync and the loop must not wait on the card.

Nothing here decides what counts as having listened to something. A line
records how long the track ran and the duration the tracklist publishes, and
the threshold between them is the reader's to choose. Fixed here, it would be
wrong for every session already written.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from .. import journal, thread
from ..config import HistoryConfig
from ..history.files import (
    SCHEMA,
    append,
    path_for,
    release_field,
    replace_line,
    stamp,
)
from ..journal import entries
from ..playback import (
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .sinks import STOP_DEADLINE_S, EventSink


@dataclass(frozen=True)
class Identity:
    """What a listen is of, once something has named it."""

    release_id: int
    artist: str
    release_title: str
    side: str
    position: str
    index: int
    title: str
    duration_ms: int | None
    fingerprint: bool
    match_similarity: float | None

    @staticmethod
    def of(snapshot: NowPlayingSnapshot) -> Identity:
        return Identity(
            release_id=snapshot.discogs_release_id,
            artist=snapshot.artist,
            release_title=snapshot.release_title,
            side=snapshot.side,
            position=snapshot.track_position,
            index=snapshot.track_index,
            title=snapshot.track_title,
            duration_ms=snapshot.duration_ms,
            fingerprint=snapshot.fingerprint_id is not None,
            match_similarity=snapshot.match_similarity,
        )

    def is_the_same_track(self, other: Identity) -> bool:
        return (self.release_id, self.side, self.index) == (
            other.release_id,
            other.side,
            other.index,
        )

    def release(self) -> dict[str, Any]:
        return release_field(self.release_id, self.artist, self.release_title)


@dataclass(frozen=True)
class Listen:
    """A track being played."""

    started_at: datetime
    identity: Identity | None = None
    # The boundary in front of this listen came from a re-identification
    # rather than from a gap: a segue the overrun check caught, or an
    # arbitration. It marks a start the level detector never saw.
    corrected: bool = False


@dataclass(frozen=True)
class Closed:
    """A track played through to a moment: the listen a line records."""

    listen: Listen
    ended_at: datetime
    ended_side: bool

    @property
    def identity(self) -> Identity | None:
        return self.listen.identity

    @property
    def started_at(self) -> datetime:
        return self.listen.started_at

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()

    def line(self) -> dict[str, Any]:
        identity = self.identity
        return {
            "v": SCHEMA,
            "kind": "listen",
            "started_at": stamp(self.started_at),
            "ended_at": stamp(self.ended_at),
            "release": identity and identity.release(),
            "track": identity
            and {
                "side": identity.side,
                "position": identity.position,
                "index": identity.index,
                "title": identity.title,
                "duration_ms": identity.duration_ms,
            },
            "anchored_by": identity
            and ("fingerprint" if identity.fingerprint else "tracklist"),
            "match_similarity": identity and identity.match_similarity,
            "corrected": self.listen.corrected,
            "ended_side": self.ended_side,
        }


@dataclass(frozen=True)
class Playback:
    """A side being played: the needle down, whatever it turned out to be."""

    started_at: datetime
    identity: Identity | None = None
    listens: int = 0

    def line(self, *, ended_at: datetime, ended_side: bool) -> dict[str, Any]:
        identity = self.identity
        return {
            "v": SCHEMA,
            "kind": "playback",
            "started_at": stamp(self.started_at),
            "ended_at": stamp(ended_at),
            "release": identity and identity.release(),
            "side": identity and identity.side,
            "listens": self.listens,
            "ended_side": ended_side,
        }


@dataclass(frozen=True)
class Append:
    """One line to add to the month ``at`` falls in.

    ``listen`` is the track the line records, for a line that records one.
    A playback line records a side and leaves it None.
    """

    line: dict[str, Any]
    at: datetime
    listen: Closed | None = None


@dataclass(frozen=True)
class Replace:
    """A listen already on disk, and what it should say instead."""

    old: Closed
    new: Closed


Write = Append | Replace


class Ledger:
    """Follows the playback events and settles what each one writes.

    Holds the track open on the platter, the side it is on, and the last
    listen written, which a late identification may still correct. Reads no
    clock and no file: every moment comes off an event, so two replays of one
    example write the same history.
    """

    def __init__(self) -> None:
        self._open: Listen | None = None
        self._playback: Playback | None = None
        # The last listen written, for a re-identification that lands after
        # the track it corrects is already on disk.
        self._last_listen: Closed | None = None
        # The latest moment any event reported, which is how far a track
        # interrupted by a shutdown is known to have run.
        self._latest: datetime | None = None

    def apply(self, event: PlaybackEvent) -> list[Write]:
        """The lines this event settles, in the order they go to disk."""
        self._latest = event.occurred_at
        match event:
            case PlaybackStarted():
                self._playback = Playback(started_at=event.occurred_at)
                return []
            case TrackStarted():
                self._open = Listen(started_at=event.occurred_at)
                return []
            case TrackIdentified():
                return self._identified(event)
            case TrackEnded():
                return self._ended(event.occurred_at, ended_side=event.side_ended)
            case PlaybackEnded():
                return self._playback_ended(
                    event.occurred_at, ended_side=not isinstance(event.ending, Lifted)
                )
            case _:
                return []

    def close(self) -> list[Write]:
        """The side still playing, written down rather than lost.

        A restart mid-side is ordinary, a deploy or a reboot, and the record
        played whether or not the process saw it end. Both lines close at the
        last moment any event reported, the furthest the side is known to
        have got.
        """
        writes: list[Write] = []
        listen = self._open
        if listen is not None:
            writes += self._ended(self._latest or listen.started_at, ended_side=False)
        playback = self._playback
        if playback is not None:
            writes += self._playback_ended(
                self._latest or playback.started_at, ended_side=False
            )
        return writes

    # -- events ---------------------------------------------------------------

    def _identified(self, event: TrackIdentified) -> list[Write]:
        identity = Identity.of(event.now_playing)
        if self._playback is not None:
            self._playback = replace(self._playback, identity=identity)
        open_listen = self._open
        if open_listen is None:
            return self._correct(event, identity)
        if (
            open_listen.identity is not None
            and not open_listen.identity.is_the_same_track(identity)
        ):
            # A different track than the one the open listen holds, starting
            # at a moment inside it: the boundary between them was never
            # detected, so close the one and open the other there.
            boundary = _anchor(event)
            writes = self._ended(boundary, ended_side=False)
            self._open = Listen(started_at=boundary, identity=identity, corrected=True)
            return writes
        self._open = replace(
            open_listen,
            identity=identity,
            started_at=_start_of(open_listen, event, identity),
        )
        return []

    def _ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        listen, self._open = self._open, None
        if listen is None:
            return []
        closed = Closed(listen, ended_at=at, ended_side=ended_side)
        self._last_listen = closed
        if self._playback is not None:
            self._playback = replace(self._playback, listens=self._playback.listens + 1)
        return [Append(closed.line(), at=closed.started_at, listen=closed)]

    def _playback_ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        playback, self._playback = self._playback, None
        if playback is None:
            return []
        line = playback.line(ended_at=at, ended_side=ended_side)
        return [Append(line, at=playback.started_at)]

    def _correct(self, event: TrackIdentified, identity: Identity) -> list[Write]:
        """Amend a listen already on disk, where the correction reaches one.

        An identification can settle after the track it is about has ended: a
        collection that grew into an unrecognized record, an arbitration that
        came back late. It reaches the last listen written, and only when
        that listen's span contains the moment being identified.
        """
        written = self._last_listen
        if written is None or not event.corrects:
            return []
        if not written.started_at <= _anchor(event) <= written.ended_at:
            return []
        corrected = replace(
            written, listen=replace(written.listen, identity=identity, corrected=True)
        )
        self._last_listen = corrected
        return [Replace(written, corrected)]


def _anchor(event: TrackIdentified) -> datetime:
    """When the identified track started.

    The playhead's offset is measured against the track, so subtracting it
    from the moment the event went out lands on the track's start. Taking
    the event's own moment instead would push every start later by however
    long the identification took to come back.
    """
    return event.occurred_at - timedelta(milliseconds=event.now_playing.play_offset_ms)


def _start_of(listen: Listen, event: TrackIdentified, identity: Identity) -> datetime:
    """Where an identification puts the start of the track already open.

    A fingerprint measured the offset, so a fingerprint moves the start. A
    tracklist inferred it from a start the level detector already found, so
    letting a tracklist move the start would have an estimate overwrite a
    measurement.
    """
    if listen.identity is None or identity.fingerprint:
        return _anchor(event)
    return listen.started_at


class HistorySink(EventSink):
    """Appends what was listened to, a line per track, a file per month."""

    def __init__(self, config: HistoryConfig):
        self._dir = config.dir
        self._ledger = Ledger()

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        await self._apply(self._ledger.close())

    async def handle(self, event: PlaybackEvent) -> None:
        await self._apply(self._ledger.apply(event))

    async def _apply(self, writes: list[Write]) -> None:
        for write in writes:
            match write:
                case Append():
                    await self._append(write)
                case Replace():
                    await self._replace(write)

    async def _append(self, write: Append) -> None:
        path = await thread.to_thread(append, self._dir, write.line, at=write.at)
        closed = write.listen
        if closed is None:
            return
        identity = closed.identity
        journal.write(
            entries.ListenRecorded(
                path=path.name,
                artist=identity.artist if identity else None,
                title=identity.title if identity else None,
                position=identity.position if identity else None,
                seconds=closed.seconds,
            )
        )

    async def _replace(self, write: Replace) -> None:
        # The line is found again by its text, in a file that has grown
        # since, so it is spelled exactly as it was appended.
        path = path_for(self._dir, write.old.started_at)
        found = await thread.to_thread(
            replace_line,
            path,
            json.dumps(write.old.line()),
            json.dumps(write.new.line()),
        )
        identity = write.new.identity
        journal.write(
            entries.ListenCorrected(
                path=path.name,
                found=found,
                artist=identity.artist if identity else None,
                title=identity.title if identity else None,
                position=identity.position if identity else None,
            )
        )
