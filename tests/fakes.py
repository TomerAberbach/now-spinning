from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import numpy as np

from now_spinning.analyze.album_session import AlbumSession
from now_spinning.analyze.held_identification import HeldIdentification
from now_spinning.analyze.identify_scheduler import IdentifyScheduler
from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.turntable import (
    SideExpectation,
    Turntable,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio import Pcm
from now_spinning.audio.clips import Clip, ClipMeasurement, build_clip
from now_spinning.audio.source import AudioSource
from now_spinning.collection.collection import (
    InMemoryCollection,
    Matches,
    Query,
    Reading,
)
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config, IdentifyConfig
from now_spinning.generation import SessionGeneration
from now_spinning.identify.acrcloud import AcrCloudIdentifier
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Unrecognized,
)
from now_spinning.notify.sinks import EventDispatcher, EventSink
from now_spinning.playback import (
    NowPlayingSnapshot,
    PlaybackEvent,
    TrackIdentified,
)
from now_spinning.process import build_album_session


class FakeSink(EventSink):
    def __init__(self) -> None:
        self.received: list[PlaybackEvent] = []

    async def handle(self, event: PlaybackEvent) -> None:
        self.received.append(event)

    @property
    def sent(self) -> list[tuple[str, NowPlayingSnapshot | None]]:
        return [
            (
                event.type,
                event.now_playing if isinstance(event, TrackIdentified) else None,
            )
            for event in self.received
        ]


def clip_of(wav: bytes = b"wav") -> Clip:
    return Clip(
        wav=wav,
        measurement=ClipMeasurement(
            rate=8_000,
            samples=160_000,
            channel_imbalance_db=0.4,
            rms_dbfs=-24.0,
            peak_dbfs=-6.0,
            clamped=0,
            antialias_loss_db=2.0,
            above_cutoff_db=-9.0,
        ),
    )


def dispatcher_with_sink() -> tuple[EventDispatcher, FakeSink]:
    sink = FakeSink()
    return EventDispatcher([sink]), sink


_RELEASE_OVERRIDES = {"artist": "artist", "release_title": "title"}
_TRACK_OVERRIDES = {
    "side": "side",
    "track_position": "position",
    "track_index": "index",
    "track_title": "title",
    "duration_ms": "duration_ms",
}


def snapshot_with(snapshot: NowPlayingSnapshot, **overrides: Any) -> NowPlayingSnapshot:
    release = replace(
        snapshot.release,
        **{
            _RELEASE_OVERRIDES[k]: v
            for k, v in overrides.items()
            if k in _RELEASE_OVERRIDES
        },
    )
    track = replace(
        snapshot.track,
        **{
            _TRACK_OVERRIDES[k]: v
            for k, v in overrides.items()
            if k in _TRACK_OVERRIDES
        },
    )
    rest = {
        k: v
        for k, v in overrides.items()
        if k not in _RELEASE_OVERRIDES and k not in _TRACK_OVERRIDES
    }
    return replace(snapshot, release=release, track=track, **rest)


def now_playing_of(sink: FakeSink, index: int) -> NowPlayingSnapshot:
    now_playing = sink.sent[index][1]
    assert now_playing is not None
    return now_playing


class FakeSource(AudioSource):
    sample_rate = 8_000
    channels = 1

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((int(self.sample_rate * seconds), 1), dtype=np.int16)


class BufferSource(FakeSource):
    def __init__(self, mono: Pcm, sample_rate: int = 44_100):
        self._mono = mono
        self.sample_rate = sample_rate

    def read_seconds(self, seconds: float) -> Pcm:
        return self._mono

    def read_latest(self, frames: int) -> Pcm:
        return self._mono[:frames]


class ClipLoggingSource(FakeSource):
    def __init__(self) -> None:
        self.requested: list[float] = []

    def read_seconds(self, seconds: float) -> Pcm:
        self.requested.append(seconds)
        return super().read_seconds(seconds)


class SilentSource(FakeSource):
    def __init__(self, *, stalled: bool):
        self._stalled = stalled
        self.stopped = False

    @property
    def stalled(self) -> bool:
        return self._stalled

    def stop(self) -> None:
        self.stopped = True


class ScriptedTurntable(Turntable):
    def __init__(
        self,
        *,
        initial: TurntableState = TurntableState.IDLE,
        source: AudioSource | None = None,
    ):
        self.state = initial
        self._source = source
        self._queued: deque[TurntableTransition] = deque()

    def emit(
        self,
        before: TurntableState,
        after: TurntableState,
        *,
        music_since: float | None = None,
    ) -> None:
        self._queued.append(TurntableTransition(before, after, music_since))

    def step(
        self, now: float, *, expect: SideExpectation | None = None
    ) -> TurntableTransition | None:
        if not self._queued:
            return None
        transition = self._queued.popleft()
        self.state = transition.next
        return transition

    def clip(self, seconds: float) -> Clip:
        if self._source is None:
            return clip_of()
        return build_clip(self._source, seconds=seconds)

    def flush(self) -> None:
        pass

    def start(self) -> None:
        if self._source is not None:
            self._source.start()

    def stop(self) -> None:
        if self._source is not None:
            self._source.stop()


class FakeIdentifier(Identifier):
    def __init__(self, ident: Identification | None):
        self.ident = ident

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        return Unrecognized() if self.ident is None else Recognized((self.ident,))

    async def aclose(self) -> None:
        pass


class FakeAcrEndpoint:
    def __init__(self, payload: dict[str, Any]):
        self._payload = payload
        self.requests = 0

    async def post(
        self,
        url: str,
        data: dict[str, str],
        files: dict[str, Any],
    ) -> SimpleNamespace:
        self.requests += 1
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: self._payload
        )


def acr_client_against(
    payload: dict[str, Any],
) -> tuple[AcrCloudIdentifier, FakeAcrEndpoint]:
    endpoint = FakeAcrEndpoint(payload)
    client = AcrCloudIdentifier(
        IdentifyConfig(), "key", "secret", client=cast("httpx2.AsyncClient", endpoint)
    )
    return client, endpoint


OBSERVED_AT = datetime(2026, 1, 1, tzinfo=UTC)


class FakeCollection(InMemoryCollection):
    def __init__(
        self,
        match: Reading | None,
        durations: DurationCache | None = None,
        *,
        accepts_requests: bool = True,
    ):
        super().__init__([])
        self.answer: Matches = () if match is None else (match,)
        self._durations = durations
        self.requests = 0
        self._accepts_requests = accepts_requests
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def match(
        self,
        query: Query,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        return self.answer

    def request_additions(self) -> int | None:
        self.requests += 1
        return self._generation if self._accepts_requests else None

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        if self._durations is not None:
            self._durations.record(release_id, position, observed_ms, at=OBSERVED_AT)


@dataclass
class AlbumSessionUnderTest:
    album: AlbumSession
    machine: ScriptedTurntable
    playhead: Playhead
    identify: IdentifyScheduler
    held: HeldIdentification
    generation: SessionGeneration
    collection: FakeCollection
    identifier: FakeIdentifier
    source: AudioSource
    events: EventDispatcher
    sink: FakeSink
    config: Config


def album(
    *,
    match: Reading | None = None,
    ident: Identification | None = None,
    collection: FakeCollection | None = None,
    identifier: FakeIdentifier | None = None,
    source: AudioSource | None = None,
    durations: DurationCache | None = None,
    events: EventDispatcher | None = None,
    sink: FakeSink | None = None,
    wall_clock: Callable[[], datetime] | None = None,
) -> AlbumSessionUnderTest:
    if events is None:
        events, sink = dispatcher_with_sink()
    assert sink is not None
    config = Config()
    collection = collection or FakeCollection(match, durations)
    identifier = identifier or FakeIdentifier(ident)
    source = source or FakeSource()
    machine = ScriptedTurntable(source=source)
    stack = build_album_session(
        config,
        machine,
        collection,
        identifier,
        events,
        **({} if wall_clock is None else {"wall_clock": wall_clock}),
    )
    return AlbumSessionUnderTest(
        album=stack.album,
        machine=machine,
        playhead=stack.playhead,
        identify=stack.identify,
        held=stack.held,
        generation=stack.generation,
        collection=collection,
        identifier=identifier,
        source=source,
        events=events,
        sink=sink,
        config=config,
    )
