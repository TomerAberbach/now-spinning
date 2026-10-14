from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime

from .. import journal, thread
from ..clock import utc_now
from ..config import HistoryConfig
from ..history.lines import (
    correct_listen,
    write_fact,
    write_listen,
    write_playback,
    write_suggestion,
)
from ..history.listens import Identity, Listen, Playback
from ..journal import entries
from ..playback import (
    Ending,
    Fact,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .sinks import STOP_DEADLINE_S, QueuedSink


@dataclass(frozen=True)
class AppendListen:
    listen: Listen


@dataclass(frozen=True)
class AppendPlayback:
    playback: Playback


@dataclass(frozen=True)
class AppendFact:
    release: ReleaseInfo
    fact: Fact
    at: datetime


@dataclass(frozen=True)
class AppendSuggestion:
    release: ReleaseInfo
    after: ReleaseInfo
    at: datetime


@dataclass(frozen=True)
class Replace:
    old_listen: Listen
    new_listen: Listen


Write = AppendListen | AppendPlayback | AppendFact | AppendSuggestion | Replace


class HistorySink(QueuedSink[Write]):
    """The only writer of the history directory, so every line goes out on
    one worker, in the order its events arrived. ``wall_clock`` stamps the
    shutdown, which no event carries: the track and the side still playing
    end when the process stops, and the last event's instant is minutes stale
    by then."""

    def __init__(
        self, config: HistoryConfig, *, wall_clock: Callable[[], datetime] = utc_now
    ):
        super().__init__(work="history.write")
        self._dir = config.dir
        self._tally = HistoryTally()
        self._wall_clock = wall_clock

    async def _process(self, item: Write) -> None:
        match item:
            case AppendListen(listen=listen):
                await self._append(listen)
            case AppendPlayback(playback=playback):
                await thread.to_thread(write_playback, self._dir, playback)
            case AppendFact(release=release, fact=fact, at=at):
                path = await thread.to_thread(write_fact, self._dir, release, fact, at)
                journal.write(
                    entries.HistoryFactRecorded(path=path.name, shape=fact.shape)
                )
            case AppendSuggestion(release=release, after=after, at=at):
                path = await thread.to_thread(
                    write_suggestion, self._dir, release, after_release=after, at=at
                )
                journal.write(
                    entries.HistorySuggestionRecorded(
                        path=path.name, release_id=release.discogs_id
                    )
                )
            case Replace(old_listen=old_listen, new_listen=new_listen):
                await self._replace(old_listen, new_listen)

    def _failed(self, item: Write, error: Exception) -> None:
        journal.write(entries.HistoryWriteFailed.of(error, write=type(item).__name__))

    async def _append(self, listen: Listen) -> None:
        path = await thread.to_thread(write_listen, self._dir, listen)
        journal.write(
            entries.HistoryListenRecorded(
                path=path.name, seconds=listen.seconds, **_named(listen.identity)
            )
        )

    async def _replace(self, old_listen: Listen, new_listen: Listen) -> None:
        path, found = await thread.to_thread(
            correct_listen, self._dir, old_listen, new_listen
        )
        journal.write(
            entries.HistoryListenCorrected(
                path=path.name, found=found, **_named(new_listen.identity)
            )
        )

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        self._enqueue_all(self._tally.close(self._wall_clock()))
        await super().stop(deadline_s=deadline_s)

    async def handle(self, event: PlaybackEvent) -> None:
        # The tally settles in memory. The fsync each line takes waits on
        # the SD card, and that is the worker's wait rather than the loop's.
        self._enqueue_all(self._tally.apply(event))

    def _enqueue_all(self, writes: list[Write]) -> None:
        for write in writes:
            self._enqueue(write)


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


class HistoryTally:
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
                ) + _told(event.ending, event.occurred_at)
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


def _told(ending: Ending, at: datetime) -> list[Write]:
    """The fact and the suggestion the ending went out with. An ending whose
    enrichment ran out of time went out with neither."""
    match ending:
        case (
            SideEnded(release=release, fact=fact, suggestion=suggestion)
            | RecordEnded(release=release, fact=fact, suggestion=suggestion)
        ):
            pass
        case _:
            return []
    writes: list[Write] = []
    if fact is not None:
        writes.append(AppendFact(release, fact, at))
    if suggestion is not None:
        writes.append(AppendSuggestion(suggestion.release, release, at))
    return writes


def _identity(snapshot: NowPlayingSnapshot) -> Identity | None:
    if not snapshot.settled:
        return None
    return Identity(
        release=snapshot.release,
        track=snapshot.track,
        fingerprint=snapshot.fingerprint_id is not None,
        match_similarity=snapshot.match_similarity,
    )


def _same_track(identity: Identity, other_identity: Identity) -> bool:
    return (
        identity.release.discogs_id,
        identity.track.side,
        identity.track.index,
    ) == (
        other_identity.release.discogs_id,
        other_identity.track.side,
        other_identity.track.index,
    )


def _anchor(event: TrackIdentified) -> datetime:
    return event.now_playing.started_at(event.occurred_at)


def _named(identity: Identity | None) -> dict[str, str | None]:
    return {
        "artist": identity.release.artist if identity else None,
        "title": identity.track.title if identity else None,
        "position": identity.track.position if identity else None,
    }
