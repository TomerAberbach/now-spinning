"""The listening history: one line per track played, kept for good.

An :class:`~now_spinning.notify.sinks.EventSink` that writes what was
listened to, in the archive the analytics read (see docs/history.md). The
journals record how a session was decided and are pruned within weeks. The
history records what was listened to and is never pruned.

A sink receives one event at a time, so a listen spans several: it opens on
``TrackStarted``, takes its identity from the ``TrackIdentified`` that
follows, and is written when ``TrackEnded`` closes it. A track still open when
the process stops is written too, so a restart mid-side keeps the track it
interrupted.

Nothing here decides what counts as having listened to something. A line
records how long the track ran and the duration the tracklist publishes, and
the threshold between them is the reader's to choose. Fixed here, it would be
wrong for every session already written.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import journal, thread
from ..config import HistoryConfig
from ..journal import entries
from ..playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .sinks import EventSink

# The line format's version, carried on every line. Bumped only when a field
# changes meaning. A new field is additive and a reader skips what it doesn't
# know.
SCHEMA = 1


def _stamp(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class _Identity:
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
    def of(snapshot: NowPlayingSnapshot) -> _Identity:
        return _Identity(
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

    def is_the_same_track(self, other: _Identity) -> bool:
        return (self.release_id, self.side, self.index) == (
            other.release_id,
            other.side,
            other.index,
        )


@dataclass(frozen=True)
class _Listen:
    """A track being played, or one played and written down."""

    started_at: datetime
    identity: _Identity | None = None
    # The boundary in front of this listen came from a re-identification
    # rather than from a gap: a segue the overrun check caught, or an
    # arbitration. It marks a start the level detector never saw.
    corrected: bool = False

    def line(self, *, ended_at: datetime, ended_side: bool) -> dict[str, Any]:
        identity = self.identity
        return {
            "v": SCHEMA,
            "kind": "listen",
            "started_at": _stamp(self.started_at),
            "ended_at": _stamp(ended_at),
            "release": identity
            and {
                "discogs_id": identity.release_id,
                "artist": identity.artist,
                "title": identity.release_title,
            },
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
            "corrected": self.corrected,
            "ended_side": ended_side,
        }


@dataclass(frozen=True)
class _Playback:
    """A side being played: the needle down, whatever it turned out to be."""

    started_at: datetime
    identity: _Identity | None = None
    listens: int = 0

    def line(self, *, ended_at: datetime, ended_side: bool) -> dict[str, Any]:
        identity = self.identity
        return {
            "v": SCHEMA,
            "kind": "playback",
            "started_at": _stamp(self.started_at),
            "ended_at": _stamp(ended_at),
            "release": identity
            and {
                "discogs_id": identity.release_id,
                "artist": identity.artist,
                "title": identity.release_title,
            },
            "side": identity and identity.side,
            "listens": self.listens,
            "ended_side": ended_side,
        }


@dataclass(frozen=True)
class _Written:
    """A line already on disk, and where it is.

    The text is kept verbatim, because correcting the line means finding it
    again in a file that has grown since.
    """

    path: Path
    text: str
    listen: _Listen
    ended_at: datetime
    ended_side: bool


class HistorySink(EventSink):
    """Appends what was listened to, a line per track, a file per month."""

    def __init__(self, config: HistoryConfig):
        self._dir = config.dir
        self._open: _Listen | None = None
        self._playback: _Playback | None = None
        self._ended_side = False
        # The last listen written, for a re-identification that lands after
        # the track it corrects is already on disk.
        self._last: _Written | None = None
        # The latest moment any event reported, which is how far a track
        # interrupted by a shutdown is known to have run. Read from the
        # events rather than from a clock of the sink's own, so two replays
        # of one example write the same history.
        self._latest: datetime | None = None

    async def stop(self) -> None:
        """Write down the side still playing, rather than losing it.

        A restart mid-side is ordinary, a deploy or a reboot, and the record
        played whether or not the process saw it end. Both lines close at the
        last moment any event reported, the furthest the side is known to
        have got.
        """
        listen, self._open = self._open, None
        if listen is not None:
            await self._write(
                listen,
                ended_at=self._latest or listen.started_at,
                ended_side=False,
            )
        playback, self._playback = self._playback, None
        if playback is not None:
            await self._append(
                playback.line(
                    ended_at=self._latest or playback.started_at, ended_side=False
                ),
                at=playback.started_at,
            )

    async def handle(self, event: PlaybackEvent) -> None:
        self._latest = event.occurred_at
        match event:
            case PlaybackStarted():
                self._playback = _Playback(started_at=event.occurred_at)
            case TrackStarted():
                self._open = _Listen(started_at=event.occurred_at)
            case TrackIdentified():
                await self._identified(event)
            case TrackEnded():
                await self._ended(event)
            case PlaybackEnded():
                await self._playback_ended(event)
            case _:
                pass

    # -- events ---------------------------------------------------------------

    async def _identified(self, event: TrackIdentified) -> None:
        identity = _Identity.of(event.now_playing)
        self._remember(identity)
        open_listen = self._open
        if open_listen is None:
            await self._correct(event, identity)
            return
        if (
            open_listen.identity is not None
            and not open_listen.identity.is_the_same_track(identity)
        ):
            # A different track than the one the open listen holds, starting
            # at a moment inside it: the boundary between them was never
            # detected, so close the one and open the other there.
            boundary = self._anchor(event)
            await self._write(open_listen, ended_at=boundary, ended_side=False)
            self._open = _Listen(started_at=boundary, identity=identity, corrected=True)
            return
        self._open = replace(
            open_listen,
            identity=identity,
            started_at=self._start_of(open_listen, event, identity),
        )

    async def _ended(self, event: TrackEnded) -> None:
        listen, self._open = self._open, None
        self._ended_side = event.side_ended
        if listen is not None:
            await self._write(
                listen, ended_at=event.occurred_at, ended_side=event.side_ended
            )

    async def _playback_ended(self, event: PlaybackEnded) -> None:
        playback, self._playback = self._playback, None
        if playback is None:
            return
        await self._append(
            playback.line(ended_at=event.occurred_at, ended_side=self._ended_side),
            at=playback.started_at,
        )
        self._ended_side = False

    # -- assembling -----------------------------------------------------------

    def _remember(self, identity: _Identity) -> None:
        """Name the side being played, for the playback line that ends it."""
        if self._playback is not None:
            self._playback = replace(self._playback, identity=identity)

    @staticmethod
    def _anchor(event: TrackIdentified) -> datetime:
        """When the identified track started.

        The playhead's offset is measured against the track, so subtracting
        it from the moment the event went out lands on the track's start.
        Taking the event's own moment instead would push every start later by
        however long the identification took to come back.
        """
        return event.occurred_at - timedelta(
            milliseconds=event.now_playing.play_offset_ms
        )

    def _start_of(
        self, listen: _Listen, event: TrackIdentified, identity: _Identity
    ) -> datetime:
        """Where an identification puts the start of the track already open.

        A fingerprint measured the offset, so a fingerprint moves the start.
        A tracklist inferred it from a start the level detector already
        found, so letting a tracklist move the start would have an estimate
        overwrite a measurement.
        """
        if listen.identity is None or identity.fingerprint:
            return self._anchor(event)
        return listen.started_at

    async def _correct(self, event: TrackIdentified, identity: _Identity) -> None:
        """Amend a listen already on disk, where the correction reaches one.

        An identification can settle after the track it is about has ended: a
        collection that grew into an unrecognized record, an arbitration that
        came back late. It reaches the last listen written, and only when
        that listen's span contains the moment being identified.
        """
        written = self._last
        if written is None or not event.corrects:
            return
        if not written.listen.started_at <= self._anchor(event) <= written.ended_at:
            return
        corrected = replace(written.listen, identity=identity, corrected=True)
        await self._rewrite(written, corrected)

    # -- files ----------------------------------------------------------------

    def _path(self, at: datetime) -> Path:
        """The file a moment belongs in: one per month, by when it started."""
        return self._dir / f"{at.strftime('%Y-%m')}.jsonl"

    async def _write(
        self, listen: _Listen, *, ended_at: datetime, ended_side: bool
    ) -> None:
        line = listen.line(ended_at=ended_at, ended_side=ended_side)
        path = await self._append(line, at=listen.started_at)
        self._last = _Written(
            path=path,
            text=json.dumps(line),
            listen=listen,
            ended_at=ended_at,
            ended_side=ended_side,
        )
        if self._playback is not None:
            self._playback = replace(self._playback, listens=self._playback.listens + 1)
        identity = listen.identity
        journal.write(
            entries.ListenRecorded(
                path=path.name,
                artist=identity.artist if identity else None,
                title=identity.title if identity else None,
                position=identity.position if identity else None,
                seconds=(ended_at - listen.started_at).total_seconds(),
            )
        )

    async def _append(self, line: dict[str, Any], *, at: datetime) -> Path:
        path = self._path(at)
        await thread.to_thread(_append_line, path, json.dumps(line))
        return path

    async def _rewrite(self, written: _Written, listen: _Listen) -> None:
        text = json.dumps(
            listen.line(ended_at=written.ended_at, ended_side=written.ended_side)
        )
        replaced = await thread.to_thread(
            _replace_line, written.path, written.text, text
        )
        identity = listen.identity
        journal.write(
            entries.ListenCorrected(
                path=written.path.name,
                found=replaced,
                artist=identity.artist if identity else None,
                title=identity.title if identity else None,
                position=identity.position if identity else None,
            )
        )
        if replaced:
            self._last = replace(written, text=text, listen=listen)


def _append_line(path: Path, text: str) -> None:
    """Add one line, durably.

    Appending is what keeps a pulled plug cheap here: the file is whatever it
    was plus however much of the new line reached the card, so a reader
    discards a torn last line and loses one track rather than the archive.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{text}\n")
        handle.flush()
        os.fsync(handle.fileno())


def _replace_line(path: Path, old: str, new: str) -> bool:
    """Swap one line for another, and report whether it was there.

    A line changes length when its track does, so the file is rewritten
    beside itself and renamed over, the way every other file here is
    replaced. Only an in-place overwrite of a growing file lets a pulled plug
    tear lines that were already safe, and a correction is rare enough that
    rewriting the month costs nothing worth saving.
    """
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        lines[lines.index(old)] = new
    except ValueError:
        return False
    temp = path.with_name(f"{path.name}.new")
    with temp.open("w", encoding="utf-8") as handle:
        handle.write("".join(f"{line}\n" for line in lines))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return True
