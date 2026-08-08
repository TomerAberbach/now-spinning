"""One process of the service: the components it needs, and the loop that runs it.

The analysis itself belongs to the three layers under ``analyze``; what is
here is the loop that steps them on the audio's own cadence, the composition
root that builds them, and the conditions only the loop can detect: a source
that has stopped delivering, and a loop that has fallen behind the audio.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

from . import journal
from .analyze.album import Album, collection_resolver
from .analyze.audio import AudioSourceSignal
from .analyze.rematch import HeldIdentification
from .analyze.report import PlaybackReporter
from .analyze.settling import SettlingPlayhead
from .analyze.spans import DurationObserver
from .analyze.turntable import StateMachine
from .audio import Pcm
from .audio.capture import AudioSource, AudioStalledError
from .audio.levels import band_rms_dbfs
from .collection.collection import Collection, Matches
from .collection.release import TrackRef
from .config import Config
from .generation import SessionGeneration
from .identify.identification import Identifier
from .identify.scheduler import IdentifyScheduler
from .journal import entries
from .notify.facts import FactFinder
from .notify.recommend import Recommender
from .notify.sinks import EventDispatcher


def build_album(
    config: Config,
    source: AudioSource,
    collection: Collection,
    identifier: Identifier,
    events: EventDispatcher,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    noise_floor_dbfs: float | None = None,
    recommender: Recommender | None = None,
    fact_finder: FactFinder | None = None,
) -> Album:
    """Compose the analysis stack, bottom up.

    The layers are built here rather than by each other, so that one place
    says what the stack is made of and a caller can hand any of the pieces in
    already made. Each layer still *drives* the one below it: what changes is
    who does the constructing, not who does the reading.

    ``measure`` is how a block of audio becomes a level, and ``wall_clock``
    is what stamps an event for the sinks. A replay hands in the trace an
    example recorded and a clock of its own, and both arrive here — where the
    stack is composed — rather than as patches over the names a layer
    imported. ``noise_floor_dbfs`` is what the floor had reached before the
    trace begins, which a replay of an example has and a live session, which
    starts with the room in front of it, does not.
    """
    machine = StateMachine(
        config.turntable,
        AudioSourceSignal(
            config, source, measure=measure, noise_floor_dbfs=noise_floor_dbfs
        ),
    )
    generation = SessionGeneration()
    playhead = SettlingPlayhead()
    resolve = collection_resolver(collection, config)
    return Album(
        config,
        machine,
        playhead,
        # Identification waits until the ring buffer holds a full clip of
        # music. Identifying at the playing transition would send mostly
        # pre-music audio (lead-in groove, needle drop).
        IdentifyScheduler[TrackRef, Matches](
            config,
            identifier,
            clip=machine.clip,
            resolve=resolve,
            generation=generation,
        ),
        HeldIdentification(collection, resolve=resolve, generation=generation),
        DurationObserver(collection),
        PlaybackReporter(
            events,
            playhead,
            wall_clock=wall_clock,
            recommender=recommender,
            fact_finder=fact_finder,
        ),
        generation,
    )


class Process:
    def __init__(self, config: Config, source: AudioSource, album: Album):
        self._config = config
        # Layer 1 owns the source's lifecycle; what is read here is its
        # health, which the layers pass through untouched.
        self._source = source
        self._album = album
        self._running = False

    def stop(self) -> None:
        self._running = False

    async def __aenter__(self) -> Self:
        """Open the source and the sinks, ready for the first :meth:`step`."""
        await self._album.__aenter__()
        self._running = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close what the entry opened."""
        self._running = False
        await self._album.__aexit__(exc_type, exc_value, traceback)

    async def step(
        self, now: float, *, heartbeat: Callable[[], None] | None = None
    ) -> None:
        """Measure one block, act on it, and poll everything time-driven."""
        await self._album.step(now)
        if heartbeat is not None:
            # Reached only by a step that measured a frame and acted on it,
            # which is what the service manager's watchdog requires.
            heartbeat()

    async def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        pacer = _Pacer(self._config.audio.block_ms / 1000.0)
        async with self:
            while self._running:
                await self.step(time.monotonic(), heartbeat=heartbeat)
                # A device that stopped delivering leaves the ring holding its
                # last audio forever, which reads as a record frozen mid-state.
                # Nothing in-process can revive it, so fail loudly and let the
                # service manager restart with a fresh stream.
                if self._source.stalled:
                    raise AudioStalledError("no audio from the capture device")
                # Stop cleanly when a finite file source is exhausted.
                if self._source.finished:
                    journal.write(entries.SourceExhausted())
                    break
                await pacer.wait_for_next_block()


class _Pacer:
    """Hold the loop to the audio's cadence, and journal when it can't."""

    def __init__(self, period_s: float):
        self._period_s = period_s
        self._deadline = time.monotonic()
        self._report_behind_at = 0.0

    async def wait_for_next_block(self) -> None:
        # Sleep to the next frame's deadline rather than for a whole period:
        # sleeping a full period after the work means every frame costs a
        # period plus however long the frame took, so the loop always runs
        # slower than the audio it is measuring.
        self._deadline += self._period_s
        behind = time.monotonic() - self._deadline
        if behind > self._period_s:
            # A busy Pi put the loop well behind. Catching up would only
            # re-read audio already analyzed, so pick the cadence up again
            # from here.
            self._report_behind(behind)
            self._deadline = time.monotonic()
        # Always yield, even with nothing left to wait for: a loop that only
        # ever runs its own step never lets the tasks it started (the
        # identify, the sinks) run at all.
        await asyncio.sleep(max(0.0, -behind))

    def _report_behind(self, behind: float) -> None:
        """Journal a loop that skipped blocks, at most once an interval.

        A loop that skips blocks is a loop that can miss an inter-track gap,
        and nothing else in a session would show it. Rationed, though: a Pi
        loaded enough to stay behind is behind on every block, and a warning
        per block is a write and a terminal line making the loop later still.
        """
        if time.monotonic() < self._report_behind_at:
            return
        journal.write(entries.LoopBehind(behind_s=behind))
        self._report_behind_at = time.monotonic() + _LOOP_BEHIND_REPORT_S


# How often a loop that stays behind is journaled. The first entry goes out
# at once. After that it is a symptom report, not a per-block counter.
_LOOP_BEHIND_REPORT_S = 60.0
