from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, ParamSpec, TypeVar

import numpy as np

from .. import journal, thread
from ..analyze.turntable import TurntableState
from ..audio import Pcm
from ..audio.source import AudioSource
from ..collection.collection import InMemoryCollection
from ..collection.durations import DurationCache
from ..collection.live import LiveCollection
from ..config import Config
from ..identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Unrecognized,
)
from ..notify.sinks import EventDispatcher, EventSink
from ..playback import (
    PlaybackEnded,
    PlaybackEvent,
    RecordEnded,
    TrackEnded,
    TrackIdentified,
)
from ..process import Process, build_album_session, build_turntable
from . import Example, TruthIdentification, playing_at

__all__ = [
    "REPLAY_EPOCH",
    "CapturingSink",
    "Clock",
    "Example",
    "Scripted",
    "TruthIdentifier",
    "drive",
    "simulate",
]


# Where a replay's wall clock starts. Any fixed instant serves, so a replay's
# calendar stamps are as reproducible as its time base.
REPLAY_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass
class Clock:
    now: float = 0.0

    def wall(self) -> datetime:
        return REPLAY_EPOCH + timedelta(seconds=self.now)


_P = ParamSpec("_P")
_T = TypeVar("_T")
_SinkT = TypeVar("_SinkT", bound=EventSink)


@dataclass(frozen=True)
class Scripted:
    no_match: set[int] = field(default_factory=set)
    confidences: dict[int, float] = field(default_factory=dict)


class TruthIdentifier(Identifier):
    # For a track the session never asked about, which has no recorded answer.
    _UNRECORDED_CONFIDENCE = 95

    def __init__(
        self,
        clock: Clock,
        example: Example,
        scripted: Scripted | None = None,
        latency_s: float = 0.0,
    ):
        self._clock = clock
        self._latency_s = latency_s
        self._example = example
        self._scripted = scripted or Scripted()
        self._asked: dict[str, int] = {}
        self.calls = 0

    def _answer(self, position: str) -> TruthIdentification | None:
        truth_identifications = self._example.truth_identifications_for(position)
        asked = self._asked.get(position, 0)
        self._asked[position] = asked + 1
        if not truth_identifications:
            return None
        return truth_identifications[min(asked, len(truth_identifications) - 1)]

    async def aclose(self) -> None:
        pass

    async def identify(self, wav: bytes) -> IdentifyOutcome:
        # Every way this stub declines is the same Unrecognized, so a replay is
        # answered as it was before outcomes were told apart.
        captured_at = self._clock.now
        # Waited on the replay clock, which only the driver advances, so the
        # wait never holds the loop.
        while self._clock.now < captured_at + self._latency_s:
            await asyncio.sleep(0)
        return _outcome(self._answer_about(captured_at))

    def _answer_about(self, captured_at: float) -> Identification | None:
        self.calls += 1
        example = self._example
        if self.calls in self._scripted.no_match:
            return None
        track_start = playing_at(example.track_starts, captured_at)
        if track_start is None:
            return None
        start_t, position = track_start.t, track_start.position
        track = next(
            track for track in example.release.tracks if track.position == position
        )
        truth_identification = self._answer(position)
        if truth_identification is not None and not truth_identification.matched:
            return None
        confidence = (
            truth_identification.confidence
            if truth_identification is not None
            and truth_identification.confidence is not None
            else self._UNRECORDED_CONFIDENCE
        )
        return Identification(
            title=(
                truth_identification.title
                if truth_identification and truth_identification.title
                else track.title
            ),
            artist=example.release.artist,
            album=(
                truth_identification.album
                if truth_identification and truth_identification.album
                else example.release.title
            ),
            fingerprint_id=f"sim-{position}",
            duration_ms=(
                truth_identification.duration_ms
                if truth_identification and truth_identification.duration_ms is not None
                else track.duration_ms
            ),
            play_offset_ms=int((captured_at - start_t) * 1000),
            confidence=self._scripted.confidences.get(self.calls, confidence),
        )


def _outcome(identification: Identification | None) -> IdentifyOutcome:
    return Unrecognized() if identification is None else Recognized((identification,))


# Enough yields for an identification to go from submitted to settled, so an
# answer lands on the block after the one that asked. A pipeline that gains an
# await needs more, and every example's expected.json says so.
_TURNS_PER_BLOCK = 8


async def _settle() -> None:
    for _ in range(_TURNS_PER_BLOCK):
        await asyncio.sleep(0)


class CapturingSink(EventSink):
    def __init__(self, clock: Clock):
        self._clock = clock
        self.events: list[dict[str, Any]] = []

    async def handle(self, event: PlaybackEvent) -> None:
        entry = {"t": round(self._clock.now, 1), "event": event.type}
        if isinstance(event, TrackIdentified):
            entry["track"] = event.now_playing.track.position
            entry["title"] = event.now_playing.track.title
        if isinstance(event, TrackIdentified) and event.corrects:
            entry["corrects"] = True
        if isinstance(event, TrackEnded) and event.side_ended:
            entry["side_ended"] = True
        if isinstance(event, PlaybackEnded) and isinstance(event.ending, RecordEnded):
            entry["record_ended"] = True
        self.events.append(entry)


async def drive(
    example: Example,
    make_sink: Callable[[Clock], _SinkT],
    *,
    duration_cache: DurationCache | None = None,
    identify_latency_s: float = 0.0,
    scripted: Scripted | None = None,
) -> tuple[_SinkT, TruthIdentifier, TurntableState]:
    clock = Clock()
    journal.set_clock(lambda: clock.now)
    levels = example.levels
    block_s = example.block_ms / 1000.0
    identifier = TruthIdentifier(clock, example, scripted, identify_latency_s)
    sink = make_sink(clock)

    def _index() -> int:
        return min(int(round(clock.now / block_s)), len(levels) - 1)

    class _LevelSource(AudioSource):
        sample_rate = 44100
        channels = 2

        def __init__(self) -> None:
            self._exhausted = False

        @property
        def finished(self) -> bool:
            return self._exhausted

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

        def read_latest(self, frames: int) -> Pcm:
            if _index() >= len(levels) - 1:
                self._exhausted = True
            return np.zeros((max(1, frames), self.channels), dtype=np.int16)

        def read_seconds(self, seconds: float) -> Pcm:
            return np.zeros((10, self.channels), dtype=np.int16)

    source = _LevelSource()
    config = Config()
    in_memory_collection = InMemoryCollection([example.release])
    collection = (
        in_memory_collection
        if duration_cache is None
        else LiveCollection(
            [example.release],
            source=None,
            release_cache=None,
            duration_cache=duration_cache,
            config=config.discogs,
            wall_clock=clock.wall,
        )
    )

    def traced_level(block: Pcm, rate: int) -> float:
        return levels[_index()]

    event_dispatcher = EventDispatcher([sink])
    analysis_stack = build_album_session(
        config,
        build_turntable(
            config,
            source,
            measure=traced_level,
            noise_floor_dbfs=example.noise_floor_dbfs,
        ),
        collection,
        identifier,
        event_dispatcher,
        wall_clock=clock.wall,
    )
    process = Process(
        source, analysis_stack.album_session, block_ms=config.audio.block_ms
    )

    with thread.on_the_calling_thread():
        async with collection, event_dispatcher, process:
            for tick in range(len(levels)):
                # A multiple rather than a running sum, which drifts and
                # shifts rounded event times.
                clock.now = tick * block_s
                await process.step(clock.now)
                await _settle()
                if source.finished:
                    break

    return sink, identifier, analysis_stack.album_session.turntable_state


async def simulate(
    example: Example,
    *,
    duration_cache: DurationCache | None = None,
    identify_latency_s: float = 0.0,
    scripted: Scripted | None = None,
) -> dict[str, Any]:
    sink, identifier, turntable_state = await drive(
        example,
        CapturingSink,
        duration_cache=duration_cache,
        identify_latency_s=identify_latency_s,
        scripted=scripted,
    )
    return {
        "events": sink.events,
        "identify_calls": identifier.calls,
        "final_state": turntable_state.value,
    }
