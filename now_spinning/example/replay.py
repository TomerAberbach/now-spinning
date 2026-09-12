from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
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
from ..process import Process, build_album_session, build_turntable, utc_now
from . import Example, TruthIdentification, playing_at

__all__ = [
    "CapturingSink",
    "Clock",
    "Example",
    "Scripted",
    "TruthIdentifier",
    "drive",
    "simulate",
]


@dataclass
class Clock:
    now: float = 0.0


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
        recorded = self._example.reports_for(position)
        asked = self._asked.get(position, 0)
        self._asked[position] = asked + 1
        if not recorded:
            return None
        return recorded[min(asked, len(recorded) - 1)]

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
        truth = playing_at(example.track_starts, captured_at)
        if truth is None:
            return None
        start, position = truth.t, truth.position
        track = next(t for t in example.release.tracks if t.position == position)
        answer = self._answer(position)
        if answer is not None and not answer.matched:
            return None
        confidence = (
            answer.confidence
            if answer is not None and answer.confidence is not None
            else self._UNRECORDED_CONFIDENCE
        )
        return Identification(
            title=(answer.title if answer and answer.title else track.title),
            artist=example.release.artist,
            album=(answer.album if answer and answer.album else example.release.title),
            fingerprint_id=f"sim-{position}",
            duration_ms=(
                answer.duration_ms
                if answer and answer.duration_ms is not None
                else track.duration_ms
            ),
            play_offset_ms=int((captured_at - start) * 1000),
            confidence=self._scripted.confidences.get(self.calls, confidence),
        )


def _outcome(ident: Identification | None) -> IdentifyOutcome:
    return Unrecognized() if ident is None else Recognized((ident,))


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
    durations: DurationCache | None = None,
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
    base = InMemoryCollection([example.release])
    collection = (
        base
        if durations is None
        else LiveCollection(
            [example.release],
            source=None,
            store=None,
            durations=durations,
            config=config.discogs,
            wall_clock=utc_now,
        )
    )

    def traced_level(block: Pcm, rate: int) -> float:
        return levels[_index()]

    events = EventDispatcher([sink])
    stack = build_album_session(
        config,
        build_turntable(
            config,
            source,
            measure=traced_level,
            noise_floor_dbfs=example.noise_floor_dbfs,
        ),
        collection,
        identifier,
        events,
    )
    process = Process(source, stack.album, block_ms=config.audio.block_ms)

    with thread.on_the_calling_thread():
        async with collection, events, process:
            for tick in range(len(levels)):
                # A multiple rather than a running sum, which drifts and
                # shifts rounded event times.
                clock.now = tick * block_s
                await process.step(clock.now)
                await _settle()
                if source.finished:
                    break

    return sink, identifier, stack.album.turntable_state


async def simulate(
    example: Example,
    *,
    durations: DurationCache | None = None,
    identify_latency_s: float = 0.0,
    scripted: Scripted | None = None,
) -> dict[str, Any]:
    sink, identifier, state = await drive(
        example,
        CapturingSink,
        durations=durations,
        identify_latency_s=identify_latency_s,
        scripted=scripted,
    )
    return {
        "events": sink.events,
        "identify_calls": identifier.calls,
        "final_state": state.value,
    }
