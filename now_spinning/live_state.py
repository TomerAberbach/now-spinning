from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from types import TracebackType
from typing import Any, Literal, Self

from . import journal
from .files import stamp
from .idle_slot import IdleSlot
from .journal import entries
from .journal.entries import Entry
from .playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .renewal import Renewable, RenewalStatus


class IdentifyProgress(StrEnum):
    ASKING = "asking"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NOT_IN_COLLECTION = "not_in_collection"
    UNRECOGNIZED = "unrecognized"
    REFUSED = "refused"
    NO_ANSWER = "no_answer"
    """The call was cancelled, failed or went unanswered."""
    GAVE_UP = "gave_up"


@dataclass(frozen=True)
class AudioState:
    turntable: str = "idle"
    level_dbfs: float | None = None
    """As last journaled, and None before the first."""
    floor_dbfs: float | None = None
    levels: tuple[LevelBatch, ...] = ()
    """The levels journaled over the last minute, oldest first, and none where the
    level trace is off."""
    dropped_blocks: int = 0
    identify: IdentifyProgress | None = None
    """Of this playback's last identify, and None before its first."""
    not_in_collection: Unowned | None = None
    """What the last answer named, where it is of no release in the collection. Kept
    when the attempts run out after it."""


@dataclass(frozen=True)
class LevelBatch:
    period_ms: int
    """How far apart the levels are."""
    dbfs: tuple[float, ...]
    """Oldest first."""


@dataclass(frozen=True)
class Unowned:
    artist: str
    title: str


@dataclass(frozen=True)
class NothingPlaying:
    kind: Literal["nothing"] = field(default="nothing", init=False)


@dataclass(frozen=True)
class Unidentified:
    """A playback whose track nothing has named."""

    kind: Literal["unidentified"] = field(default="unidentified", init=False)


@dataclass(frozen=True)
class TrackPlaying:
    now_playing: NowPlayingSnapshot
    started_at: datetime
    """When the track began, which its position is counted from."""
    kind: Literal["track"] = field(default="track", init=False)


@dataclass(frozen=True)
class BetweenTracks:
    after: NowPlayingSnapshot | None
    """The track that ended, where it was named."""
    side_ended: bool
    kind: Literal["between_tracks"] = field(default="between_tracks", init=False)


@dataclass(frozen=True)
class SideOver:
    ending: SideEnded
    kind: Literal["side_ended"] = field(default="side_ended", init=False)


@dataclass(frozen=True)
class RecordOver:
    ending: RecordEnded
    kind: Literal["record_ended"] = field(default="record_ended", init=False)


Playing = (
    NothingPlaying | Unidentified | TrackPlaying | BetweenTracks | SideOver | RecordOver
)


@dataclass(frozen=True)
class PanelStatus:
    showing: str | None
    """card, blank, status:<kind>, or an idle screen's slot. None before the first
    paint."""
    painted_at: datetime | None
    """When ``showing`` was last painted in full."""
    painting: str | None
    """What a full refresh under way paints."""
    failed: bool
    """Whether the last paint failed."""
    queued: IdleSlot | None
    next_slot: IdleSlot | None
    """Where the rotation's own order goes next. A slot with nothing to show is
    passed over. None with the history off."""
    moves_at: datetime | None
    """When the rotation's next move is due, where one is."""


@dataclass(frozen=True)
class LiveState:
    """What the process is doing now."""

    audio: AudioState = AudioState()
    playing: Playing = NothingPlaying()
    panel: PanelStatus | None = None
    """None where there is no panel."""
    renewals: Mapping[Renewable, RenewalStatus] = field(default_factory=lambda: {})


def playing_after(playing: Playing, event: PlaybackEvent) -> Playing:
    match event:
        case PlaybackStarted() | TrackStarted():
            return Unidentified()
        case TrackIdentified(now_playing=now_playing, occurred_at=occurred_at):
            return TrackPlaying(now_playing, now_playing.started_at(occurred_at))
        case TrackEnded(side_ended=side_ended):
            track = playing.now_playing if isinstance(playing, TrackPlaying) else None
            return BetweenTracks(track, side_ended)
        case PlaybackEnded(ending=SideEnded() as ending):
            return SideOver(ending)
        case PlaybackEnded(ending=RecordEnded() as ending):
            return RecordOver(ending)
        case _:
            return NothingPlaying()


def encoded(live_state: LiveState) -> dict[str, Any]:
    """As JSON holds it."""
    return json.loads(json.dumps(asdict(live_state), default=stamp))


def after(live_state: LiveState, entry: Entry) -> LiveState:
    return replace(live_state, audio=_audio_after(live_state.audio, entry))


def _audio_after(audio: AudioState, entry: Entry) -> AudioState:
    if _is_late(audio, entry):
        return audio
    if (progress := _IDENTIFY_PROGRESS.get(type(entry))) is not None:
        return replace(
            audio,
            identify=progress,
            not_in_collection=_unowned_after(audio.not_in_collection, entry),
        )
    match entry:
        case entries.TurntableTransitioned():
            return replace(
                audio,
                turntable=entry.to_state,
                level_dbfs=entry.level_dbfs,
                floor_dbfs=entry.floor,
                identify=(
                    None if entry.to_state == "idle" else _unanswered(audio.identify)
                ),
                not_in_collection=(
                    None if entry.to_state == "idle" else audio.not_in_collection
                ),
            )
        case entries.Levels(block_ms=block_ms, dbfs=dbfs, floor=floor):
            return replace(
                audio,
                level_dbfs=dbfs[-1],
                floor_dbfs=floor,
                levels=_last_minute((*audio.levels, LevelBatch(block_ms, dbfs))),
            )
        case entries.AudioDroppedBlocks(total=total):
            return replace(audio, dropped_blocks=total)
        case (
            entries.IdentifyScheduled()
            | entries.IdentifyReturned(recognized=False)
            | entries.OffloadStale(task="identify")
            | entries.OffloadTimedOut(task="identify")
            | entries.OffloadFailed(task="identify")
        ):
            return replace(audio, identify=_unanswered(audio.identify))
        case _:
            return audio


def _is_late(audio: AudioState, entry: Entry) -> bool:
    """A late attempt leaves a track shown as given up on, until one is accepted
    or names a record not in the collection."""
    match entry:
        case entries.IdentifyRequest(late=True):
            return True
        case (
            entries.IdentifyBelowMinConfidence()
            | entries.IdentifyRejectedCredit()
            | entries.IdentifyRejectedUnreachable()
            | entries.IdentifyUnrecognized()
            | entries.IdentifyRefused()
        ):
            return audio.identify is IdentifyProgress.GAVE_UP
        case _:
            return False


def _last_minute(batches: tuple[LevelBatch, ...]) -> tuple[LevelBatch, ...]:
    """Without the batches wholly before it."""
    covered_ms = 0
    for at in reversed(range(len(batches))):
        covered_ms += batches[at].period_ms * len(batches[at].dbfs)
        if covered_ms >= _MINUTE_MS:
            return batches[at:]
    return batches


_MINUTE_MS = 60_000


def _unowned_after(unowned: Unowned | None, entry: Entry) -> Unowned | None:
    match entry:
        case entries.IdentifyNotInCollection(
            artist=artist, title=title, low_confidence=None
        ):
            return Unowned(artist, title)
        case entries.IdentifyGaveUp():
            return unowned
        case _:
            return None


def _unanswered(identify: IdentifyProgress | None) -> IdentifyProgress | None:
    """A call still out when what follows it happens was not answered."""
    if identify is IdentifyProgress.ASKING:
        return IdentifyProgress.NO_ANSWER
    return identify


_IDENTIFY_PROGRESS: dict[type[Entry], IdentifyProgress] = {
    entries.IdentifyRequest: IdentifyProgress.ASKING,
    entries.IdentifyAccepted: IdentifyProgress.ACCEPTED,
    entries.IdentifyBelowMinConfidence: IdentifyProgress.REJECTED,
    entries.IdentifyRejectedCredit: IdentifyProgress.REJECTED,
    entries.IdentifyRejectedUnreachable: IdentifyProgress.REJECTED,
    entries.IdentifyNotInCollection: IdentifyProgress.NOT_IN_COLLECTION,
    entries.IdentifyUnrecognized: IdentifyProgress.UNRECOGNIZED,
    entries.IdentifyRefused: IdentifyProgress.REFUSED,
    entries.IdentifyGaveUp: IdentifyProgress.GAVE_UP,
}


class LiveObserver:
    """Keeps the live state from the entries the process journals, the playback
    events, the panel and the renewals."""

    def __init__(self, *, heartbeat_s: float = 10.0):
        self._heartbeat_s = heartbeat_s
        self._live_state = LiveState()
        self._changes: set[asyncio.Event] = set()
        self._stop_observing: Callable[[], None] | None = None

    async def __aenter__(self) -> Self:
        loop = asyncio.get_running_loop()

        def observe(entry: Entry) -> None:
            # Entries are written from threads too, and one left behind can
            # outlive the loop.
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(self._apply, entry)

        self._stop_observing = journal.observe(observe)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._stop_observing is not None:
            self._stop_observing()

    def play(self, event: PlaybackEvent) -> None:
        playing = playing_after(self._live_state.playing, event)
        self._become(replace(self._live_state, playing=playing))

    def show_panel(self, panel: PanelStatus) -> None:
        self._become(replace(self._live_state, panel=panel))

    def show_renewals(self, renewals: Mapping[Renewable, RenewalStatus]) -> None:
        self._become(replace(self._live_state, renewals=renewals))

    def _apply(self, entry: Entry) -> None:
        self._become(after(self._live_state, entry))

    def _become(self, live_state: LiveState) -> None:
        if live_state == self._live_state:
            return
        self._live_state = live_state
        for changed in self._changes:
            changed.set()

    async def watch(self) -> AsyncGenerator[LiveState, None]:
        """The state now, then at each change. A slow reader misses the states
        between. The state is repeated every heartbeat, so a reader that has
        gone is found out."""
        changed = asyncio.Event()
        self._changes.add(changed)
        try:
            while True:
                changed.clear()
                yield self._live_state
                try:
                    async with asyncio.timeout(self._heartbeat_s):
                        await changed.wait()
                except TimeoutError:
                    pass
        finally:
            self._changes.discard(changed)
