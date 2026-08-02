"""The stubs a session is built from, and a builder that holds them.

An album is composed of a state machine, a playhead, an identify schedule and
a collection. A test that wants to start from the middle of a side has to say
where those are, so it builds them itself and keeps the references, rather
than reaching into the album for what it just handed in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import numpy as np

from record_keeper.analysis.album import Album, collection_resolver
from record_keeper.analysis.audio import AudioSourceSignal
from record_keeper.analysis.rematch import HeldIdentification
from record_keeper.analysis.reporting import PlaybackReporter
from record_keeper.analysis.spans import DurationObserver
from record_keeper.analysis.tracker import Tracker
from record_keeper.analysis.turntable import StateMachine
from record_keeper.audio import Pcm
from record_keeper.audio.capture import AudioSource
from record_keeper.catalog.collection import InMemoryCollection, Match
from record_keeper.catalog.durations import DurationCache
from record_keeper.catalog.release import TrackRef
from record_keeper.config import Config, IdentifyConfig
from record_keeper.epoch import Epoch
from record_keeper.identify.acrcloud import AcrClient
from record_keeper.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    NoMatch,
)
from record_keeper.identify.scheduler import IdentifyScheduler
from record_keeper.notify.eink.screen import LastPlayed, last_played
from record_keeper.notify.sinks import EventDispatcher, EventSink
from record_keeper.playback import (
    NowPlayingSnapshot,
    PlaybackEvent,
    TrackIdentified,
)


class FakeSink(EventSink):
    """Captures dispatched events, whole and as (type, now_playing) pairs."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, NowPlayingSnapshot | None]] = []
        self.received: list[PlaybackEvent] = []

    async def handle(self, event: PlaybackEvent) -> None:
        now_playing = event.now_playing if isinstance(event, TrackIdentified) else None
        self.sent.append((event.type, now_playing))
        self.received.append(event)


def last_played_of(event: PlaybackEvent | None) -> LastPlayed | None:
    """What a screen following ``event`` would name as last played."""
    if not isinstance(event, TrackIdentified):
        return None
    return last_played(event.now_playing)


def dispatcher_with_sink() -> tuple[EventDispatcher, FakeSink]:
    sink = FakeSink()
    return EventDispatcher([sink]), sink


def now_playing_of(sink: FakeSink, index: int) -> NowPlayingSnapshot:
    """The now_playing of the event the sink captured at ``index``."""
    now_playing = sink.sent[index][1]
    assert now_playing is not None
    return now_playing


class FakeSource(AudioSource):
    """An AudioSource whose frames only have to exist."""

    sample_rate = 8_000
    channels = 1

    @property
    def finished(self) -> bool:
        return False

    @property
    def stalled(self) -> bool:
        return False

    @property
    def overruns(self) -> int:
        return 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((int(self.sample_rate * seconds), 1), dtype=np.int16)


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
    def finished(self) -> bool:
        return False

    @property
    def stalled(self) -> bool:
        return self._stalled

    @property
    def overruns(self) -> int:
        return 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stopped = True

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((frames, self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((10, self.channels), dtype=np.int16)


class FakeIdentifier(Identifier):
    """An identifier that answers with the one identification it was given.

    ``None`` means the service answered and nothing matched, which is the
    ordinary way a clip fails to be recognized.
    """

    def __init__(self, ident: Identification | None):
        self._ident = ident

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        return NoMatch() if self._ident is None else Matched(self._ident)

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


class FakeCollection(InMemoryCollection):
    """A collection that answers every query with the one match it was given.

    TimedCollection cannot stand in for this: it matches against the releases
    it holds, while these tests need an answer fixed regardless of the ident.
    So an observed duration is written straight through to the cache, and the
    off-loop write is covered where it lives, in test_durations.py.
    """

    def __init__(self, match: Match | None, durations: DurationCache | None = None):
        super().__init__([])
        self._match = match
        self._durations = durations
        self.requests = 0
        self._accepts_requests = True
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Match | None:
        return self._match

    def request_additions(self) -> int | None:
        self.requests += 1
        return self._generation if self._accepts_requests else None

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        if self._durations is not None:
            self._durations.record(release_id, position, observed_ms)


@dataclass
class AlbumUnderTest:
    """An album and the collaborators it was composed from."""

    album: Album
    machine: StateMachine
    tracker: Tracker
    identify: IdentifyScheduler[TrackRef, Match]
    epoch: Epoch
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
) -> AlbumUnderTest:
    """Compose an album from stubs, keeping every piece.

    Mirrors ``session.build_album``, but built out rather than called, because
    what a test needs is the collaborators and not just the album.
    """
    if events is None:
        events, sink = dispatcher_with_sink()
    assert sink is not None
    config = Config()
    collection = collection or FakeCollection(match, durations)
    identifier = identifier or FakeIdentifier(ident)
    source = source or FakeSource()
    machine = StateMachine(config.turntable, AudioSourceSignal(config, source))
    tracker = Tracker()
    epoch = Epoch()
    resolve = collection_resolver(collection, config)
    identify = IdentifyScheduler[TrackRef, Match](
        config,
        identifier,
        clip=machine.clip,
        resolve=resolve,
        epoch=epoch,
    )
    album = Album(
        config,
        machine,
        tracker,
        identify,
        HeldIdentification(collection, resolve=resolve, epoch=epoch),
        DurationObserver(collection),
        PlaybackReporter(events, tracker),
        epoch,
    )
    return AlbumUnderTest(
        album=album,
        machine=machine,
        tracker=tracker,
        identify=identify,
        epoch=epoch,
        collection=collection,
        identifier=identifier,
        source=source,
        events=events,
        sink=sink,
        config=config,
    )
