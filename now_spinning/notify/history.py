from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime

from .. import journal, thread
from ..clock import utc_now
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


@dataclass(frozen=True)
class AppendListen:
    listen: Listen


@dataclass(frozen=True)
class AppendPlayback:
    playback: Playback


@dataclass(frozen=True)
class Replace:
    old_listen: Listen
    new_listen: Listen


Write = AppendListen | AppendPlayback | Replace


class HistorySink(EventSink):
    """``wall_clock`` stamps the shutdown, the one moment the sink writes
    down that no event carries: the track and the side still playing end
    when the process stops, and the last event's instant is minutes stale by
    then."""

    def __init__(
        self, config: HistoryConfig, *, wall_clock: Callable[[], datetime] = utc_now
    ):
        self._dir = config.dir
        self._ledger = HistoryLedger()
        self._wall_clock = wall_clock
        self._queue: asyncio.Queue[Write] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.create_task(self._run(), name="history-writer")

    async def _run(self) -> None:
        while True:
            write = await self._queue.get()
            try:
                await self._apply(write)
            except Exception as error:
                journal.write(
                    entries.HistoryWriteFailed.of(error, write=type(write).__name__)
                )
            finally:
                self._queue.task_done()

    async def _apply(self, write: Write) -> None:
        match write:
            case AppendListen(listen=listen):
                await self._append(listen)
            case AppendPlayback(playback=playback):
                await thread.to_thread(playbacks.write, self._dir, playback)
            case Replace(old_listen=old_listen, new_listen=new_listen):
                await self._replace(old_listen, new_listen)

    async def _append(self, listen: Listen) -> None:
        path = await thread.to_thread(listens.write, self._dir, listen)
        journal.write(
            entries.HistoryListenRecorded(
                path=path.name, seconds=listen.seconds, **_named(listen.identity)
            )
        )

    async def _replace(self, old_listen: Listen, new_listen: Listen) -> None:
        path, found = await thread.to_thread(
            listens.correct, self._dir, old_listen, new_listen
        )
        journal.write(
            entries.HistoryListenCorrected(
                path=path.name, found=found, **_named(new_listen.identity)
            )
        )

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        self._enqueue(self._ledger.close(self._wall_clock()))
        worker, self._worker = self._worker, None
        if worker is None:
            return
        try:
            await asyncio.wait_for(self._queue.join(), deadline_s)
        except TimeoutError:
            pass
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    async def handle(self, event: PlaybackEvent) -> None:
        # The ledger settles in memory. The fsync each line takes waits on
        # the SD card, and that is the worker's wait rather than the loop's.
        self._enqueue(self._ledger.apply(event))

    def _enqueue(self, writes: list[Write]) -> None:
        for write in writes:
            self._queue.put_nowait(write)


@dataclass(frozen=True)
class OpenListen:
    started_at: datetime
    identity: Identity | None = None
    corrected: bool = False

    def closed(self, at: datetime, *, ended_side: bool) -> Listen:
        return Listen(
            started_at=self.started_at,
            ended_at=max(at, self.started_at),
            identity=self.identity,
            corrected=self.corrected,
            ended_side=ended_side,
        )


class HistoryLedger:
    def __init__(self) -> None:
        self._open_listen: OpenListen | None = None
        self._open_playback: OpenPlayback | None = None
        self._last_listen: Listen | None = None
        self._latest: datetime | None = None

    def apply(self, event: PlaybackEvent) -> list[Write]:
        self._latest = event.occurred_at
        match event:
            case PlaybackStarted():
                self._open_playback = OpenPlayback(started_at=event.occurred_at)
                return []
            case TrackStarted():
                self._open_listen = OpenListen(started_at=event.occurred_at)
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

    def _identified(self, event: TrackIdentified) -> list[Write]:
        # While two pressings are in doubt the snapshot names the likeliest,
        # and a release id written on that guess is wrong for one of them. The
        # listen runs on with no identity, like one nothing identified, until
        # a settled identification names it or it closes as it is.
        identity = _identity(event.now_playing)
        if identity is not None and self._open_playback is not None:
            self._open_playback = replace(self._open_playback, identity=identity)
        open_listen = self._open_listen
        if open_listen is None:
            return [] if identity is None else self._correct(event, identity)
        if open_listen.identity is not None and (
            identity is None or not _same_track(open_listen.identity, identity)
        ):
            boundary = _anchor(event)
            if boundary <= open_listen.started_at:
                # The other track has been playing since before this one was
                # thought to start, so this one was never played.
                self._open_listen = OpenListen(
                    started_at=self._start_of(open_listen, event, identity),
                    identity=identity,
                    corrected=True,
                )
                return []
            writes = self._ended(boundary, ended_side=False)
            self._open_listen = OpenListen(
                started_at=boundary, identity=identity, corrected=True
            )
            return writes
        self._open_listen = replace(
            open_listen,
            identity=identity,
            started_at=self._start_of(open_listen, event, identity),
            corrected=open_listen.corrected or event.corrects,
        )
        return []

    def _correct(self, event: TrackIdentified, identity: Identity) -> list[Write]:
        written_listen = self._last_listen
        if written_listen is None or not event.corrects:
            return []
        if not written_listen.started_at <= _anchor(event) <= written_listen.ended_at:
            return []
        corrected_listen = replace(written_listen, identity=identity, corrected=True)
        self._last_listen = corrected_listen
        return [Replace(written_listen, corrected_listen)]

    def _start_of(
        self,
        open_listen: OpenListen,
        event: TrackIdentified,
        identity: Identity | None,
    ) -> datetime:
        # A fingerprint measured its offset. A tracklist inferred its start
        # from the one the level detector found, and an estimate must not
        # overwrite that measurement. Neither reaches back into the track
        # written before it, whose end the level detector heard, nor before
        # the needle drop, which a re-drop mid-track comes after. An unsettled
        # identification moves nothing: its start is written only once
        # something settled names the track it belongs to.
        if identity is None or (
            open_listen.identity is not None and not identity.fingerprint
        ):
            return open_listen.started_at
        started_at = _anchor(event)
        written = self._last_listen
        if written is not None:
            started_at = max(started_at, written.ended_at)
        if self._open_playback is not None:
            started_at = max(started_at, self._open_playback.started_at)
        return started_at

    def close(self, at: datetime) -> list[Write]:
        """Settle the track and the side still playing at ``at``, the
        shutdown instant, or at the last event where that came later."""
        if self._latest is not None:
            at = max(at, self._latest)
        writes = self._ended(at, ended_side=False)
        writes += self._playback_ended(at, ended_side=False)
        return writes

    def _ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        open_listen, self._open_listen = self._open_listen, None
        if open_listen is None:
            return []
        closed_listen = open_listen.closed(at, ended_side=ended_side)
        self._last_listen = closed_listen
        if self._open_playback is not None:
            self._open_playback = replace(
                self._open_playback, listens=self._open_playback.listens + 1
            )
        return [AppendListen(closed_listen)]

    def _playback_ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        open_playback, self._open_playback = self._open_playback, None
        if open_playback is None:
            return []
        return [AppendPlayback(open_playback.closed(at, ended_side=ended_side))]


@dataclass(frozen=True)
class OpenPlayback:
    started_at: datetime
    identity: Identity | None = None
    listens: int = 0

    def closed(self, at: datetime, *, ended_side: bool) -> Playback:
        return Playback(
            started_at=self.started_at,
            ended_at=max(at, self.started_at),
            identity=self.identity,
            listens=self.listens,
            ended_side=ended_side,
        )


def _identity(snapshot: NowPlayingSnapshot) -> Identity | None:
    if not snapshot.settled:
        return None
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


def _same_track(identity: Identity, other_identity: Identity) -> bool:
    return (identity.release_id, identity.side, identity.index) == (
        other_identity.release_id,
        other_identity.side,
        other_identity.index,
    )


def _anchor(event: TrackIdentified) -> datetime:
    return event.now_playing.started_at(event.occurred_at)


def _named(identity: Identity | None) -> dict[str, str | None]:
    return {
        "artist": identity.artist if identity else None,
        "title": identity.title if identity else None,
        "position": identity.position if identity else None,
    }
