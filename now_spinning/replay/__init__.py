"""Replay an example through the real pipeline with only the edges stubbed.

An example (``examples/<album>/data.jsonl``) is a journal: the release's
tracklist, the level trace, and the ground-truth track starts the journal
itself cannot hold (see docs/journal.md). Rather than reimplement the analysis
loop, this drives the production :meth:`Process.run` and stubs only what
can't run in a test: a virtual clock (``time`` in the process), the
audio→level boundary (the measurement handed to ``build_album`` returns the
recorded level for the current virtual moment), the audio source (a dummy —
its frames only feed the stubbed measurement and the identifier stub), the
identifier itself (returns the ground truth), and the Discogs fetch (the
release comes from the example). Offloaded work runs on the calling thread,
so a step settles where the example says it did rather than wherever a real
thread happened to get scheduled. So the loop, the three analysis layers,
and the identify logic under test are exactly production's.

The replay uses current ``Config()`` defaults, never the config recorded on an
example's ``session.started``: a threshold change has to show up as an
``expected.json`` diff, which is what these examples are for.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar

import numpy as np

from .. import journal, thread
from ..analyze.turntable import TurntableState
from ..audio import Pcm
from ..audio.capture import AudioSource
from ..collection.collection import InMemoryCollection
from ..collection.durations import DurationCache
from ..collection.live import LiveCollection
from ..config import Config
from ..identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    NoMatch,
)
from ..notify.sinks import EventDispatcher, EventSink
from ..playback import (
    PlaybackEnded,
    PlaybackEvent,
    RecordEnded,
    TrackEnded,
    TrackIdentified,
)
from ..process import Process, build_album, build_machine, utc_now
from .example import Example, TruthIdentification, playing_at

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
    """The replay clock: one mutable cell the driver advances and the stubs read."""

    now: float = 0.0


_P = ParamSpec("_P")
_T = TypeVar("_T")
_SinkT = TypeVar("_SinkT", bound=EventSink)


@dataclass(frozen=True)
class Scripted:
    """Identify calls a caller wants to go badly, keyed by call number.

    The one thing in a replay that no session recorded: an example holds what
    was played, and this is what a test wants to happen to it, such as a call
    that matches nothing or a call that comes back too weak to accept.
    """

    no_match: set[int] = field(default_factory=set)
    confidences: dict[int, float] = field(default_factory=dict)


class TruthIdentifier(Identifier):
    """Answers as the session was answered, about whatever is playing at the
    virtual time.

    The example holds every answer (``truth.identification``): the confidences,
    the albums named, the recording lengths a tracklist lacks, the titles that
    differ, and the asks that matched nothing at all. Those are replayed in the
    order they were given, per track — a track asked about three times answers
    the first ask as it was answered first, and a fourth ask keeps the last
    answer. What is *not* recorded is the play offset: it is recomputed from
    the virtual clock, so an example stays coherent when a timing change moves
    when the pipeline asks.

    Only a track the session never asked about has no recorded answer, and
    that alone is invented: a confident match built from the tracklist, which
    is almost certainly what would have come back had anything asked.

    ``scripted`` is the one thing here that no session recorded: a caller
    exercising a recovery path a session didn't happen to exercise says which
    calls fail, and which come back weak. Keyed by call number rather than by
    track, and kept beside the identifier rather than on the example, because
    an example holds what was played and this is what a test wants to happen.

    ``latency_s`` models the round trip a real identify pays. A recorded
    example otherwise models identification as free — the stub answers in the
    same virtual instant it is asked — so nothing exercises what the loop does
    while an identification is outstanding. A real identify uploads ~190 KB
    from a Pi and waits on a service, which takes seconds: long enough to span
    an entire inter-track gap. The wait is measured on the replay clock, which
    only the driver's own loop advances, so waiting here does not hold the loop
    up, exactly as a real round trip no longer does.
    """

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
        """The recorded answer to this ask about ``position``, if any."""
        recorded = self._example.reports_for(position)
        asked = self._asked.get(position, 0)
        self._asked[position] = asked + 1
        if not recorded:
            return None
        return recorded[min(asked, len(recorded) - 1)]

    async def aclose(self) -> None:
        """Nothing was opened: the answers were already in the example."""

    async def identify(self, wav: bytes) -> IdentifyOutcome:
        # Every way this stub declines — a scripted no-match, nothing playing
        # at that virtual moment, a recorded miss — is the same NoMatch, so a
        # replay stays exactly as answered before outcomes were told apart.
        captured_at = self._clock.now
        while self._clock.now < captured_at + self._latency_s:
            await asyncio.sleep(0)
        return _outcome(self._answer_about(captured_at))

    def _answer_about(self, captured_at: float) -> Identification | None:
        """The answer about the audio playing at ``captured_at``.

        The clip, not the answer, is what fixes the moment: an offset read
        against the moment the answer came back would stretch every track
        start by however long the round trip took.
        """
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
    """What the stub answered, in the vocabulary an identifier answers in."""
    return NoMatch() if ident is None else Matched((ident,))


# How many turns of the loop each block is given before the next one starts.
# The real loop sleeps out the rest of its block and the tasks it started run
# in that time; here the clock does not move on its own, so the yields have to
# be counted out. Comfortably more than an identification needs to get from
# submitted to settled, which is what fixes the answer to the block after the
# one that asked rather than some later one.
#
# A pipeline that gains an await needs more of them, and the failure is not
# silent: an answer arriving a block later moves the event times in every
# example's expected.json, so the suite says so.
_TURNS_PER_BLOCK = 8


async def _settle() -> None:
    """Give whatever the step started its share of the loop."""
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
    """Replay an example a block at a time, into ``make_sink``.

    Returns ``(sink, identifier, state)`` once the level trace is exhausted.

    ``identify_latency_s`` gives the identifier stub a round trip on the replay clock,
    so an identification is outstanding across several blocks rather than
    answering in the instant it was asked. ``scripted`` makes chosen calls go
    badly.
    """
    clock = Clock()
    # The journal stamps ``t`` and every ``Elapsed`` field from one clock, and
    # the analysis hands it moments off this one, so it reads this one too.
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
            # The recorded levels drive band_rms_dbfs (stubbed); the audio only
            # has to exist. Exhaust the source once the last level is reached.
            if _index() >= len(levels) - 1:
                self._exhausted = True
            return np.zeros((max(1, frames), self.channels), dtype=np.int16)

        def read_seconds(self, seconds: float) -> Pcm:
            return np.zeros((10, self.channels), dtype=np.int16)  # the stub ignores it

    source = _LevelSource()
    # With no cache to write to, exactly the object a session composes without
    # one — so the examples that pass none can't drift from their goldens.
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

    # Composed exactly as __main__ composes it, so what the examples pin is
    # the production wiring and not a second one that resembles it.
    # The clock is set to an exact multiple of the block rather than
    # accumulated — accumulating 0.1s drifts and shifts rounded event times.
    def traced_level(block: Pcm, rate: int) -> float:
        return levels[_index()]

    events = EventDispatcher([sink])
    stack = build_album(
        config,
        build_machine(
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
    """Run one example through the pipeline; return its observable output."""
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
