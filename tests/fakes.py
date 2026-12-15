from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Any

import httpx2
import numpy as np

from now_spinning.analyze.album_session import AlbumSession
from now_spinning.analyze.duration_observer import DurationObserver
from now_spinning.analyze.held_identification import HeldIdentification
from now_spinning.analyze.identify_scheduler import IdentifyScheduler
from now_spinning.analyze.playback_reporter import PlaybackReporter
from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.resolve import resolver_over
from now_spinning.analyze.turntable import (
    SideExpectation,
    TrackEndDensity,
    Turntable,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio.clips import UnmixedClip, read_clip
from now_spinning.audio.pcm import Pcm
from now_spinning.audio.recorder import Recorder
from now_spinning.audio.source import AudioSource
from now_spinning.clock import utc_now
from now_spinning.collection.collection import (
    InMemoryCollection,
    Query,
    Reading,
)
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.geocode import Geocoder
from now_spinning.collection.release import TrackRef
from now_spinning.collection.source import ContactSource
from now_spinning.config import AudioConfig, Config, IdentifyConfig
from now_spinning.control import ControlServer
from now_spinning.generation import SessionGeneration
from now_spinning.history.lines import ListenLine, PlaybackLine
from now_spinning.history.listens import Identity, Listen, Playback
from now_spinning.identify.acrcloud import AcrCloudIdentifier
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Unrecognized,
)
from now_spinning.live_state import LiveObserver
from now_spinning.notify.sinks import EventDispatcher, EventSink
from now_spinning.place import Place
from now_spinning.playback import (
    Ending,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    ReleaseInfo,
    TrackIdentified,
    TrackInfo,
)
from now_spinning.renewal import Renewals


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


_RELEASE_OVERRIDES = {"artist": "artist", "release_title": "title"}
_TRACK_OVERRIDES = {
    "side": "side",
    "track_position": "position",
    "track_index": "index",
    "track_title": "title",
    "duration_ms": "duration_ms",
}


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


def playback_ended_of(sink: FakeSink) -> PlaybackEnded:
    (event,) = [event for event in sink.received if isinstance(event, PlaybackEnded)]
    return event


def ended_playback(at: datetime, ending: Ending | None = None) -> PlaybackEnded:
    """A playback that ended at ``at``, begun there too for a test that reads
    nothing of when it began."""
    return PlaybackEnded(occurred_at=at, ending=ending or Lifted(), started_at=at)


def history_playback(
    release: ReleaseInfo, started_at: datetime, ended_at: datetime
) -> Playback:
    """A side of ``release`` that played out, holding one heard track."""
    return Playback(
        started_at=started_at,
        ended_at=ended_at,
        identity=_heard_identity(release),
        listens=1,
        ended_side=True,
    )


def history_listen(
    release: ReleaseInfo, started_at: datetime, ended_at: datetime
) -> Listen:
    """The heard track of ``history_playback``'s side."""
    return Listen(
        started_at=started_at,
        ended_at=ended_at,
        identity=_heard_identity(release),
        corrected=False,
        ended_side=True,
    )


def _heard_identity(release: ReleaseInfo) -> Identity:
    return Identity(
        release=release,
        track=TrackInfo(
            side="A", position="A1", index=1, title="Opener", duration_ms=200_000
        ),
        fingerprint=True,
        title_similarity=None,
    )


def playback_line(
    started_at: datetime, *, hours: float, release_id: int = 1, side: str = "A"
) -> PlaybackLine:
    """A side of hours as the history reads it back."""
    return PlaybackLine(
        started_at=started_at,
        ended_at=started_at + timedelta(hours=hours),
        release_id=release_id,
        side=side,
    )


def listen_line(
    started_at: datetime, *, minutes: float, release_id: int = 1
) -> ListenLine:
    """A track of minutes as the history reads it back."""
    return ListenLine(
        started_at=started_at,
        ended_at=started_at + timedelta(minutes=minutes),
        release_id=release_id,
        duration_ms=None,
        ended_side=False,
    )


ENDED_RELEASE = ReleaseInfo(
    discogs_id=1, artist="Miles Davis", title="Kind of Blue", cover_image=None
)
"""The release of an ending a test reads nothing of."""


def now_playing_of(sink: FakeSink, index: int) -> NowPlayingSnapshot:
    now_playing = sink.sent[index][1]
    assert now_playing is not None
    return now_playing


class FakeIdentifierEndpoint:
    """Answers every request with one status and payload, counting them."""

    def __init__(
        self,
        payload: object,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ):
        self._payload = payload
        self._status = status
        self._headers = headers
        self.requests = 0

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests += 1
        return httpx2.Response(self._status, json=self._payload, headers=self._headers)


def identifier_against(
    payload: object, *, status: int = 200, headers: dict[str, str] | None = None
) -> tuple[AcrCloudIdentifier, FakeIdentifierEndpoint]:
    endpoint = FakeIdentifierEndpoint(payload, status=status, headers=headers)
    identifier = AcrCloudIdentifier(
        IdentifyConfig(),
        "key",
        "secret",
        transport=httpx2.MockTransport(endpoint.answer),
    )
    return identifier, endpoint


class FakeCollection(InMemoryCollection):
    def __init__(
        self,
        reading: Reading | None,
        duration_cache: DurationCache | None = None,
        *,
        accepts_requests: bool = True,
    ):
        super().__init__([], duration_cache)
        self.readings: tuple[Reading, ...] = () if reading is None else (reading,)
        self.requests = 0
        self._accepts_requests = accepts_requests
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def find(
        self,
        query: Query,
        threshold: float,
        *,
        preferred_track_ref: TrackRef | None = None,
    ) -> tuple[Reading, ...]:
        return self.readings

    def request_additions(self) -> int | None:
        self.requests += 1
        return self._generation if self._accepts_requests else None


class FakeIdentifier(Identifier):
    def __init__(self, identification: Identification | None):
        self.identification = identification

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        if self.identification is None:
            return Unrecognized()
        return Recognized((self.identification,))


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
        self._track_end_density: TrackEndDensity | None = None

    @property
    def track_end_density(self) -> TrackEndDensity | None:
        return self._track_end_density

    def measure_track_end(self, density: TrackEndDensity) -> None:
        self._track_end_density = density

    def emit(self, transition: TurntableTransition) -> None:
        self._queued.append(transition)

    def step(
        self,
        now: float,
        *,
        side_expectation: SideExpectation | None = None,
        before_journaled: Callable[[TurntableTransition], None],
    ) -> TurntableTransition | None:
        if not self._queued:
            return None
        transition = self._queued.popleft()
        before_journaled(transition)
        self.state = transition.to_state
        return transition

    def clip(self, seconds: float) -> UnmixedClip:
        if self._source is None:
            return unmixed_clip()
        return read_clip(self._source, seconds=seconds)

    def flush(self) -> None:
        pass


@dataclass
class AlbumSessionUnderTest:
    album_session: AlbumSession
    turntable: ScriptedTurntable
    playhead: Playhead
    identify_scheduler: IdentifyScheduler
    held_identification: HeldIdentification
    session_generation: SessionGeneration
    collection: FakeCollection
    identifier: FakeIdentifier
    sink: FakeSink
    config: Config


def album_session(
    *,
    reading: Reading | None = None,
    identification: Identification | None = None,
    collection: FakeCollection | None = None,
    identifier: FakeIdentifier | None = None,
    audio_source: AudioSource | None = None,
    duration_cache: DurationCache | None = None,
    wall_clock: Callable[[], datetime] | None = None,
) -> AlbumSessionUnderTest:
    event_dispatcher, sink = dispatcher_with_sink()
    config = Config()
    collection = collection or FakeCollection(reading, duration_cache)
    identifier = identifier or FakeIdentifier(identification)
    audio_source = audio_source or FakeSource()
    turntable = ScriptedTurntable(source=audio_source)
    session_generation = SessionGeneration()
    playhead = Playhead()
    resolve = resolver_over(
        collection, config.discogs.min_title_similarity, config.identify
    )
    identify_scheduler = IdentifyScheduler(
        config.audio,
        config.identify,
        identifier,
        read_clip=turntable.clip,
        resolve=resolve,
        session_generation=session_generation,
    )
    held_identification = HeldIdentification(
        collection, resolve=resolve, session_generation=session_generation
    )
    playback_reporter = PlaybackReporter(
        event_dispatcher, playhead, wall_clock=wall_clock or utc_now
    )
    return AlbumSessionUnderTest(
        album_session=AlbumSession(
            config.identify,
            turntable,
            playhead,
            identify_scheduler,
            held_identification,
            DurationObserver(collection),
            playback_reporter,
            session_generation,
        ),
        turntable=turntable,
        playhead=playhead,
        identify_scheduler=identify_scheduler,
        held_identification=held_identification,
        session_generation=session_generation,
        collection=collection,
        identifier=identifier,
        sink=sink,
        config=config,
    )


def unmixed_clip() -> UnmixedClip:
    return UnmixedClip(pcm=np.zeros((8_000, 2), dtype=np.int16), sample_rate=8_000)


def dispatcher_with_sink() -> tuple[EventDispatcher, FakeSink]:
    sink = FakeSink()
    return EventDispatcher([sink]), sink


class FakeSource(AudioSource):
    sample_rate = 8_000
    channels = 1

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((int(self.sample_rate * seconds), 1), dtype=np.int16)


class BufferSource(FakeSource):
    def __init__(self, mono_pcm: Pcm, sample_rate: int = 44_100):
        self._mono_pcm = mono_pcm
        self.sample_rate = sample_rate

    def read_seconds(self, seconds: float) -> Pcm:
        return self._mono_pcm

    def read_latest(self, frames: int) -> Pcm:
        return self._mono_pcm[:frames]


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

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.stopped = True


class Clock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ScriptedContacts(ContactSource):
    def __init__(self, contacts_by_company_id: dict[int, str]) -> None:
        self.contacts_by_company_id = contacts_by_company_id
        self.asked: list[int] = []

    async def contact(self, company_id: int) -> str | None:
        self.asked.append(company_id)
        return self.contacts_by_company_id.get(company_id)


class ScriptedGeocoder(Geocoder):
    def __init__(self, places_by_contact: dict[str, Place]) -> None:
        self.places_by_contact = places_by_contact

    async def geocode(self, contact: str) -> Place | None:
        return self.places_by_contact.get(contact)


def no_renewals() -> Renewals:
    """Renewals for a process with every one of them off."""
    return Renewals({}, lambda _: None)


def a_server(socket_path: Path) -> ControlServer:
    return ControlServer(
        socket_path,
        Recorder(AudioConfig(sample_rate=8000, channels=1)),
        LiveObserver(),
        no_renewals(),
    )
