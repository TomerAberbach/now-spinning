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

What a line contains is the history package's business: the sink hands it
a :class:`~now_spinning.history.listens.Listen` or a
:class:`~now_spinning.history.playbacks.Playback` and spells no key.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from .. import journal, thread
from ..config import HistoryConfig
from ..history import listens, playbacks
from ..history.listens import Identity, Listen
from ..history.playbacks import Playback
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


def _identity(snapshot: NowPlayingSnapshot) -> Identity:
    return Identity(
        release_id=snapshot.release.discogs_id,
        artist=snapshot.release.artist,
        release_title=snapshot.release.title,
        side=snapshot.track.side,
        position=snapshot.track.position,
        index=snapshot.track.index,
        title=snapshot.track.title,
        duration_ms=snapshot.track.duration_ms,
        fingerprint=snapshot.fingerprint_id is not None,
        match_similarity=snapshot.match_similarity,
    )


def _same_track(a: Identity, b: Identity) -> bool:
    return (a.release_id, a.side, a.index) == (b.release_id, b.side, b.index)


@dataclass(frozen=True)
class OpenListen:
    """A track being played."""

    started_at: datetime
    identity: Identity | None = None
    # The boundary in front of this listen came from a re-identification
    # rather than from a gap: a segue the overrun check caught, or an
    # arbitration. It marks a start the level detector never saw.
    corrected: bool = False

    def closed(self, at: datetime, *, ended_side: bool) -> Listen:
        return Listen(
            started_at=self.started_at,
            ended_at=at,
            identity=self.identity,
            corrected=self.corrected,
            ended_side=ended_side,
        )


@dataclass(frozen=True)
class OpenPlayback:
    """A side being played: the needle down, whatever it turned out to be."""

    started_at: datetime
    identity: Identity | None = None
    listens: int = 0

    def closed(self, at: datetime, *, ended_side: bool) -> Playback:
        return Playback(
            started_at=self.started_at,
            ended_at=at,
            identity=self.identity,
            listens=self.listens,
            ended_side=ended_side,
        )


@dataclass(frozen=True)
class AppendListen:
    """One track played, to add to the history."""

    listen: Listen


@dataclass(frozen=True)
class AppendPlayback:
    """One side played, to add to the history."""

    playback: Playback


@dataclass(frozen=True)
class Replace:
    """A listen already on disk, and what it should say instead."""

    old: Listen
    new: Listen


Write = AppendListen | AppendPlayback | Replace


class Ledger:
    """Follows the playback events and settles what each one writes.

    Holds the track open on the platter, the side it is on, and the last
    listen written, which a late identification may still correct. Reads no
    clock and no file: every moment comes off an event, so two replays of one
    example write the same history.
    """

    def __init__(self) -> None:
        self._open: OpenListen | None = None
        self._playback: OpenPlayback | None = None
        # The last listen written, for a re-identification that arrives after
        # the track it corrects is already on disk.
        self._last_listen: Listen | None = None
        # The latest moment any event reported, which is how far a track
        # interrupted by a shutdown is known to have run.
        self._latest: datetime | None = None

    def apply(self, event: PlaybackEvent) -> list[Write]:
        """The lines this event settles, in the order they go to disk."""
        self._latest = event.occurred_at
        match event:
            case PlaybackStarted():
                self._playback = OpenPlayback(started_at=event.occurred_at)
                return []
            case TrackStarted():
                self._open = OpenListen(started_at=event.occurred_at)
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

    def _identified(self, event: TrackIdentified) -> list[Write]:
        identity = _identity(event.now_playing)
        if self._playback is not None:
            self._playback = replace(self._playback, identity=identity)
        open_listen = self._open
        if open_listen is None:
            return self._correct(event, identity)
        if open_listen.identity is not None and not _same_track(
            open_listen.identity, identity
        ):
            # A different track than the one the open listen holds, starting
            # at a moment inside it: the boundary between them was never
            # detected, so close the one and open the other there.
            boundary = _anchor(event)
            writes = self._ended(boundary, ended_side=False)
            self._open = OpenListen(
                started_at=boundary, identity=identity, corrected=True
            )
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
        closed = listen.closed(at, ended_side=ended_side)
        self._last_listen = closed
        if self._playback is not None:
            self._playback = replace(self._playback, listens=self._playback.listens + 1)
        return [AppendListen(closed)]

    def _playback_ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        playback, self._playback = self._playback, None
        if playback is None:
            return []
        return [AppendPlayback(playback.closed(at, ended_side=ended_side))]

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
        corrected = replace(written, identity=identity, corrected=True)
        self._last_listen = corrected
        return [Replace(written, corrected)]


def _anchor(event: TrackIdentified) -> datetime:
    """When the identified track started."""
    return event.now_playing.started_at(event.occurred_at)


def _start_of(
    listen: OpenListen, event: TrackIdentified, identity: Identity
) -> datetime:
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
                case AppendListen(listen=listen):
                    await self._append(listen)
                case AppendPlayback(playback=playback):
                    await thread.to_thread(playbacks.write, self._dir, playback)
                case Replace(old=old, new=new):
                    await self._replace(old, new)

    async def _append(self, listen: Listen) -> None:
        path = await thread.to_thread(listens.write, self._dir, listen)
        journal.write(
            entries.ListenRecorded(
                path=path.name, seconds=listen.seconds, **_named(listen.identity)
            )
        )

    async def _replace(self, old: Listen, new: Listen) -> None:
        path, found = await thread.to_thread(listens.correct, self._dir, old, new)
        journal.write(
            entries.ListenCorrected(path=path.name, found=found, **_named(new.identity))
        )


def _named(identity: Identity | None) -> dict[str, str | None]:
    """The track a history entry is of, or nothing where nothing named it."""
    return {
        "artist": identity.artist if identity else None,
        "title": identity.title if identity else None,
        "position": identity.position if identity else None,
    }
