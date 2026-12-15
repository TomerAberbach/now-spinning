from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from .. import journal, thread
from ..clock import utc_now
from ..collection.collection import Collection
from ..config import HistoryConfig
from ..files import stamp
from ..history.lines import (
    correct_listen,
    correct_playback,
    write_fact,
    write_listen,
    write_playback,
    write_suggestion,
)
from ..history.listens import Identity, Listen, Playback
from ..history.naming import NamedSide, sides_to_name
from ..journal import entries
from ..playback import (
    Ending,
    Fact,
    IdentifiedAs,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    PlayedOut,
    ReleaseInfo,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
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
    listen: Listen
    """As corrected. It ran when the listen written did."""


@dataclass(frozen=True)
class NameSides:
    """Names the sides written unnamed that the collection can name now."""


Write = (
    AppendListen | AppendPlayback | AppendFact | AppendSuggestion | Replace | NameSides
)


class HistorySink(QueuedSink[Write]):
    """The only writer of the history directory, so every line goes out on
    one worker, in the order its events arrived. ``wall_clock`` stamps the
    shutdown, which no event carries: the track and the side still playing
    end when the process stops, and the last event's instant is minutes stale
    by then."""

    def __init__(
        self,
        config: HistoryConfig,
        collection: Collection,
        *,
        min_title_similarity: float,
        wall_clock: Callable[[], datetime] = utc_now,
    ):
        super().__init__(task="history.write")
        self._dir = config.dir
        self._collection = collection
        self._min_title_similarity = min_title_similarity
        self._collection_watch: asyncio.Task[None] | None = None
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
            case Replace(listen=listen):
                await self._replace(listen)
            case NameSides():
                await self._name_sides()

    def _failed(self, item: Write, error: Exception) -> None:
        journal.write(entries.HistoryWriteFailed.of(error, write=type(item).__name__))

    async def _append(self, listen: Listen) -> None:
        path = await thread.to_thread(write_listen, self._dir, listen)
        journal.write(
            entries.HistoryListenRecorded(
                path=path.name, seconds=listen.seconds, **_named(listen.identity)
            )
        )

    async def _replace(self, listen: Listen) -> None:
        path, found = await thread.to_thread(correct_listen, self._dir, listen)
        journal.write(
            entries.HistoryListenCorrected(
                path=path.name, found=found, **_named(listen.identity)
            )
        )

    async def _name_sides(self) -> None:
        if self._collection_watch is None:
            # Stopping, where the search would use up the deadline of the lines
            # still to write. The next start searches again.
            return
        named_sides = await thread.to_thread(
            sides_to_name,
            self._dir,
            self._collection,
            min_title_similarity=self._min_title_similarity,
            now=self._wall_clock(),
        )
        for named_side in named_sides:
            await self._name_side(named_side)

    async def _name_side(self, named_side: NamedSide) -> None:
        # The listens last, because a side with none left to name is never
        # looked at again.
        playback, identity = named_side.playback, named_side.playback.identity
        path, found = await thread.to_thread(correct_playback, self._dir, playback)
        journal.write(
            entries.HistorySideNamed(
                path=path.name,
                found=found,
                release_id=identity.release.discogs_id,
                artist=identity.release.artist,
                title=identity.release.title,
                side=identity.track.side,
                started_at=stamp(playback.started_at),
                listens=len(named_side.listens),
            )
        )
        if not found:
            return
        for listen in named_side.listens:
            await self._replace(listen)

    async def start(self) -> None:
        await super().start()
        if self._collection_watch is None:
            self._enqueue(NameSides())
            self._collection_watch = asyncio.create_task(
                self._watch_collection(self._collection.generation),
                name="history.collection",
            )

    async def _watch_collection(self, generation: int) -> None:
        while True:
            generation = await self._collection.wait_past(generation)
            self._enqueue(NameSides())

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        collection_watch, self._collection_watch = self._collection_watch, None
        if collection_watch is not None:
            collection_watch.cancel()
        self._enqueue_all(self._tally.close(self._wall_clock()))
        await super().stop(deadline_s=deadline_s)

    async def handle(self, event: PlaybackEvent) -> None:
        # The tally updates in memory. The fsync each line takes waits on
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

    def closed(
        self, at: datetime, *, ended_side: bool, identified_as: IdentifiedAs | None
    ) -> Listen:
        return Listen(
            started_at=self.started_at,
            ended_at=max(at, self.started_at),
            identity=self.identity,
            corrected=self.corrected,
            ended_side=ended_side,
            identified_as=identified_as if self.identity is None else None,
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
                self._open_listen = OpenListen(
                    started_at=self._not_before_this_track(event.started_at)
                )
                return []
            case TrackIdentified():
                return self._identified(event)
            case TrackEnded():
                return self._ended(
                    event.occurred_at,
                    ended_side=event.side_ended,
                    identified_as=event.identified_as,
                )
            case PlaybackEnded():
                return self._playback_ended(
                    event.occurred_at, ended_side=isinstance(event.ending, PlayedOut)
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
        writes = self._open_listen_identified(open_listen, event, identity)
        if identity is not None:
            writes += self._unname_mistaken(identity)
            writes += self._name_earlier(event)
        return writes

    def _open_listen_identified(
        self,
        open_listen: OpenListen,
        event: TrackIdentified,
        identity: Identity | None,
    ) -> list[Write]:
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

    def _unname_mistaken(self, identity: Identity) -> list[Write]:
        """Takes back the names of earlier listens once another record is
        identified as the one playing."""
        open_playback = self._open_playback
        if open_playback is None or open_playback.named_late_as in (
            None,
            identity.release.discogs_id,
        ):
            return []
        return self._rename_written(
            open_playback, [None] * len(open_playback.written), named_late_as=None
        )

    def _name_earlier(self, event: TrackIdentified) -> list[Write]:
        """Names the playback's written listens after the tracks before the one
        now playing, where none has a name and each fits its track. One that
        fits no track leaves them all unnamed, because any of the gaps may
        then be a rest rather than a track change."""
        open_listen, open_playback = self._open_listen, self._open_playback
        earlier, release = event.earlier_on_side, event.now_playing.release
        if open_listen is None or open_playback is None or not earlier:
            return []
        written = open_playback.written
        if len(written) != len(earlier) or any(listen.identity for listen in written):
            return []
        if not _each_fits(written, open_listen.started_at, earlier):
            return []
        return self._rename_written(
            open_playback,
            [
                Identity(
                    release=release,
                    track=track,
                    fingerprint=False,
                    title_similarity=None,
                )
                for track in earlier
            ],
            named_late_as=release.discogs_id,
        )

    def _rename_written(
        self,
        open_playback: OpenPlayback,
        identities: Sequence[Identity | None],
        *,
        named_late_as: int | None,
    ) -> list[Write]:
        written = open_playback.written
        renamed = tuple(
            replace(listen, identity=identity, corrected=True)
            for listen, identity in zip(written, identities, strict=True)
        )
        self._open_playback = replace(
            open_playback, written=renamed, named_late_as=named_late_as
        )
        self._last_listen = renamed[-1]
        return [Replace(listen) for listen in renamed]

    def _correct(self, event: TrackIdentified, identity: Identity) -> list[Write]:
        written_listen = self._last_listen
        if written_listen is None or not event.corrects:
            return []
        if not written_listen.started_at <= _anchor(event) <= written_listen.ended_at:
            return []
        corrected_listen = replace(written_listen, identity=identity, corrected=True)
        self._last_listen = corrected_listen
        if self._open_playback is not None:
            self._open_playback = self._open_playback.with_replaced(
                written_listen, corrected_listen
            )
        return [Replace(corrected_listen)]

    def _start_of(
        self,
        open_listen: OpenListen,
        event: TrackIdentified,
        identity: Identity | None,
    ) -> datetime:
        # A fingerprint measured its offset. A tracklist inferred its start
        # from the gap the turntable detected, and an estimate must not
        # overwrite that measurement. An unsettled identification moves
        # nothing: its start is written only once something settled names the
        # track it belongs to.
        if identity is None or (
            open_listen.identity is not None and not identity.fingerprint
        ):
            return open_listen.started_at
        return self._not_before_this_track(_anchor(event))

    def _not_before_this_track(self, started_at: datetime) -> datetime:
        # A start reaches back neither into the track written before it, whose
        # end the turntable detected, nor before the needle drop, which a
        # re-drop mid-track comes after.
        written = self._last_listen
        if written is not None:
            started_at = max(started_at, written.ended_at)
        if self._open_playback is not None:
            started_at = max(started_at, self._open_playback.started_at)
        return started_at

    def close(self, at: datetime) -> list[Write]:
        """Close the listen and the playback still open at ``at``, the
        shutdown instant, or at the last event where that came later."""
        if self._latest is not None:
            at = max(at, self._latest)
        writes = self._ended(at, ended_side=False)
        writes += self._playback_ended(at, ended_side=False)
        return writes

    def _ended(
        self,
        at: datetime,
        *,
        ended_side: bool,
        identified_as: IdentifiedAs | None = None,
    ) -> list[Write]:
        open_listen, self._open_listen = self._open_listen, None
        if open_listen is None:
            return []
        closed_listen = open_listen.closed(
            at, ended_side=ended_side, identified_as=identified_as
        )
        self._last_listen = closed_listen
        if self._open_playback is not None:
            self._open_playback = replace(
                self._open_playback,
                written=(*self._open_playback.written, closed_listen),
                named_late_as=None,
            )
        return [AppendListen(closed_listen)]

    def _playback_ended(self, at: datetime, *, ended_side: bool) -> list[Write]:
        open_playback, self._open_playback = self._open_playback, None
        if open_playback is None:
            return []
        written = open_playback.written
        # The ending is a lift where no release was told, even past a run-out.
        ended_side = ended_side or (bool(written) and written[-1].ended_side)
        writes: list[Write] = [
            AppendPlayback(open_playback.closed(at, ended_side=ended_side))
        ]
        if any(listen.identity is None and listen.identified_as for listen in written):
            # The collection may have gained the record while the side played.
            writes.append(NameSides())
        return writes


@dataclass(frozen=True)
class OpenPlayback:
    started_at: datetime
    identity: Identity | None = None
    written: tuple[Listen, ...] = ()
    named_late_as: int | None = None
    """The release every written listen was named after late, until a listen is
    written after them."""

    def with_replaced(self, old_listen: Listen, new_listen: Listen) -> OpenPlayback:
        return replace(
            self,
            written=tuple(
                new_listen if listen == old_listen else listen
                for listen in self.written
            ),
        )

    def closed(self, at: datetime, *, ended_side: bool) -> Playback:
        return Playback(
            started_at=self.started_at,
            ended_at=max(at, self.started_at),
            identity=self.identity,
            listens=len(self.written),
            ended_side=ended_side,
        )


def _told(ending: Ending, at: datetime) -> list[Write]:
    """The fact and the suggestion the ending went out with. An ending whose
    enrichment ran out of time went out with neither."""
    if not isinstance(ending, PlayedOut):
        return []
    writes: list[Write] = []
    if ending.fact is not None:
        writes.append(AppendFact(ending.release, ending.fact, at))
    if ending.suggestion is not None:
        writes.append(AppendSuggestion(ending.suggestion.release, ending.release, at))
    return writes


def _identity(snapshot: NowPlayingSnapshot) -> Identity | None:
    if not snapshot.settled:
        return None
    return Identity(
        release=snapshot.release,
        track=snapshot.track,
        fingerprint=snapshot.fingerprint_id is not None,
        title_similarity=snapshot.title_similarity,
    )


def _each_fits(
    written: Sequence[Listen], next_start: datetime, tracks: Sequence[TrackInfo]
) -> bool:
    next_starts = [*(listen.started_at for listen in written[1:]), next_start]
    return all(
        _fits(listen, next_start, track)
        for listen, next_start, track in zip(written, next_starts, tracks, strict=True)
    )


def _fits(listen: Listen, next_start: datetime, track: TrackInfo) -> bool:
    """A duration counts anything from the music alone to the music and the
    gap after it."""
    if track.duration_ms is None:
        return False
    duration_s = track.duration_ms / 1000
    with_gap_s = (next_start - listen.started_at).total_seconds()
    return (
        listen.seconds - _DURATION_TOLERANCE_S
        <= duration_s
        <= with_gap_s + _DURATION_TOLERANCE_S
    )


_DURATION_TOLERANCE_S = 10.0
"""A duration a sleeve prints is off by seconds."""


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
