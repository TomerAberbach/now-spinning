"""The stubs a process is built from, and a builder that holds them.

An album is composed of a state machine, a playhead, an identify schedule and
a collection. A test that wants to start from the middle of a side has to say
where those are, so it builds them itself and keeps the references, rather
than reaching into the album for what it just handed in.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import numpy as np

from now_spinning.analyze.album import Album
from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.rematch import HeldIdentification
from now_spinning.analyze.scheduler import IdentifyScheduler
from now_spinning.analyze.turntable import (
    SideExpectation,
    Turntable,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio import Pcm
from now_spinning.audio.capture import AudioSource
from now_spinning.audio.clips import Clip, ClipMeasurement, build_clip
from now_spinning.collection.collection import (
    InMemoryCollection,
    Match,
    Matches,
    Query,
)
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config, IdentifyConfig
from now_spinning.generation import SessionGeneration
from now_spinning.identify.acrcloud import AcrClient
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    NoMatch,
)
from now_spinning.notify.sinks import EventDispatcher, EventSink
from now_spinning.playback import (
    NowPlayingSnapshot,
    PlaybackEvent,
    TrackIdentified,
)
from now_spinning.process import build_album


class FakeSink(EventSink):
    """Captures dispatched events, whole and as (type, now_playing) pairs."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, NowPlayingSnapshot | None]] = []
        self.received: list[PlaybackEvent] = []

    async def handle(self, event: PlaybackEvent) -> None:
        now_playing = event.now_playing if isinstance(event, TrackIdentified) else None
        self.sent.append((event.type, now_playing))
        self.received.append(event)


def clip_of(wav: bytes = b"wav") -> Clip:
    """A clip whose measurement is of a healthy one: a 20 s clip of music
    well under full scale, with the anti-alias filter working."""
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
    """``snapshot`` with ``overrides`` applied, each to the part that holds it.

    Keyed by the flat names a test reads naturally (``track_title``,
    ``release_title``), routed to the release, the track or the snapshot.
    """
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
    """The now_playing of the event the sink captured at ``index``."""
    now_playing = sink.sent[index][1]
    assert now_playing is not None
    return now_playing


class FakeSource(AudioSource):
    """An AudioSource whose audio only has to exist."""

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
    """A source that answers with one fixed mono buffer, for measuring what a
    clip built from known audio comes out as."""

    def __init__(self, mono: Pcm, sample_rate: int = 44_100):
        self._mono = mono
        self.sample_rate = sample_rate

    def read_seconds(self, seconds: float) -> Pcm:
        return self._mono

    def read_latest(self, frames: int) -> Pcm:
        return self._mono[:frames]


class ClipLoggingSource(FakeSource):
    """A source that logs how long a clip it was asked for."""

    def __init__(self) -> None:
        self.requested: list[float] = []

    def read_seconds(self, seconds: float) -> Pcm:
        self.requested.append(seconds)
        return super().read_seconds(seconds)


class SilentSource(AudioSource):
    """A source whose audio is all silence; ``stalled`` is the test's lever."""

    sample_rate = 44100
    channels = 2

    def __init__(self, *, stalled: bool):
        self._stalled = stalled
        self.stopped = False

    @property
    def stalled(self) -> bool:
        return self._stalled

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stopped = True

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((frames, self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((10, self.channels), dtype=np.int16)


class ScriptedMachine(Turntable):
    """A turntable whose transitions the test queues rather than measures.

    What the rules conclude from a signal is covered in test_turntable.py.
    What an album test needs is a chosen transition at a chosen moment, so
    the album can be driven through its own :meth:`Album.step`.

    ``source`` is where a clip comes from and what the lifecycle reaches,
    for a test about either. Without one a clip is a healthy stand-in.
    """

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
        """Queue the transition the next step reports.

        ``music_since`` is the onset the real machine would have measured a
        debounce before a transition into ``playing``, which a caller gives
        where it is what the test is about.
        """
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
    """An identifier that answers with the one identification it was given.

    ``None`` means the service answered and nothing matched, which is the
    ordinary way a clip fails to be recognized.
    """

    def __init__(self, ident: Identification | None):
        self.ident = ident

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        return NoMatch() if self.ident is None else Matched((self.ident,))

    async def aclose(self) -> None:
        pass


class FakeAcrEndpoint:
    """Stands in for the ACR HTTP endpoint; counts the requests it serves."""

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


def acr_client_against(payload: dict[str, Any]) -> tuple[AcrClient, FakeAcrEndpoint]:
    """A real client answering out of one canned ACR payload."""
    endpoint = FakeAcrEndpoint(payload)
    client = AcrClient(
        IdentifyConfig(), "key", "secret", client=cast("httpx2.AsyncClient", endpoint)
    )
    return client, endpoint


# When a fake collection says an observation was taken. Fixed, because no
# test here asks when.
OBSERVED_AT = datetime(2026, 1, 1, tzinfo=UTC)


class FakeCollection(InMemoryCollection):
    """A collection that answers every query with the one match it was given.

    LiveCollection cannot stand in for this: it matches against the releases
    it holds, while these tests need an answer fixed regardless of the ident.
    So an observed duration is written straight through to the cache, and the
    off-loop write is covered where it lives, in test_durations.py.
    """

    def __init__(self, match: Match | None, durations: DurationCache | None = None):
        super().__init__([])
        self.answer: Matches = () if match is None else (match,)
        self._durations = durations
        self.requests = 0
        self._accepts_requests = True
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
class AlbumUnderTest:
    """An album and the collaborators it was composed from."""

    album: Album
    machine: ScriptedMachine
    playhead: Playhead
    identify: IdentifyScheduler
    held: HeldIdentification
    generation: SessionGeneration
    collection: FakeCollection
    identifier: FakeIdentifier
    source: AudioSource
    events: EventDispatcher
    sink: FakeSink
    config: Config = field(default_factory=Config)


def album(
    *,
    match: Match | None = None,
    ident: Identification | None = None,
    collection: FakeCollection | None = None,
    identifier: FakeIdentifier | None = None,
    source: AudioSource | None = None,
    durations: DurationCache | None = None,
    events: EventDispatcher | None = None,
    sink: FakeSink | None = None,
    wall_clock: Callable[[], datetime] | None = None,
) -> AlbumUnderTest:
    """Compose an album from stubs, keeping every piece.

    Composed by ``process.build_album`` itself, over a scripted turntable,
    so what a test drives is the production wiring and not a second one
    that resembles it.
    """
    if events is None:
        events, sink = dispatcher_with_sink()
    assert sink is not None
    config = Config()
    collection = collection or FakeCollection(match, durations)
    identifier = identifier or FakeIdentifier(ident)
    source = source or FakeSource()
    machine = ScriptedMachine(source=source)
    stack = build_album(
        config,
        machine,
        collection,
        identifier,
        events,
        **({} if wall_clock is None else {"wall_clock": wall_clock}),
    )
    return AlbumUnderTest(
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
