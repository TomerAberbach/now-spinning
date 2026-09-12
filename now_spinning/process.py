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
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

from . import journal
from .analyze.album import Album
from .analyze.audio import AudioSourceSignal, LevelTrace, coarsen_after_s
from .analyze.playhead import Playhead
from .analyze.rematch import HeldIdentification
from .analyze.report import PlaybackReporter
from .analyze.resolve import collection_resolver
from .analyze.scheduler import IdentifyScheduler
from .analyze.spans import DurationObserver
from .analyze.turntable import StateMachine, Turntable
from .audio import Pcm
from .audio.capture import AudioSource, AudioStalledError
from .audio.levels import band_rms_dbfs
from .collection.collection import Collection
from .config import Config
from .generation import SessionGeneration
from .identify.identification import Identifier
from .journal import entries
from .playback import EventOutlet


def utc_now() -> datetime:
    """The wall clock every calendar instant is stamped from."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Stack:
    """The analysis stack, and every piece it was composed from.

    A caller that only runs it takes ``album``. A caller that drives it by
    hand, or reads what a step did, holds the collaborators it was handed
    rather than reaching into the album for them, and gets them from the one
    place that says what the stack is made of rather than from a second
    wiring that resembles it.
    """

    album: Album
    machine: Turntable
    playhead: Playhead
    identify: IdentifyScheduler
    held: HeldIdentification
    durations: DurationObserver
    reporter: PlaybackReporter
    generation: SessionGeneration


def build_signal(
    config: Config,
    source: AudioSource,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    noise_floor_dbfs: float | None = None,
) -> AudioSourceSignal:
    """Compose layer 1 over ``source``.

    ``measure`` is how a block of audio becomes a level. A replay hands in
    the trace an example recorded, and it arrives here — where the stack is
    composed — rather than as a patch over the name a layer imported.
    ``noise_floor_dbfs`` is what the floor had reached before the trace
    begins, which a replay of an example has and a live session, which
    starts with the room in front of it, does not.

    The level trace is journal policy, so its settings are read here and
    the layer is handed the trace rather than the journal section.
    """
    return AudioSourceSignal(
        config.audio,
        config.turntable,
        source,
        trace=LevelTrace(
            levels=config.journal.levels,
            block_ms=config.audio.block_ms,
            idle_period_s=config.journal.idle_level_period_s,
            coarsen_after_s=coarsen_after_s(config.turntable),
        ),
        measure=measure,
        noise_floor_dbfs=noise_floor_dbfs,
    )


def build_machine(
    config: Config,
    source: AudioSource,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    noise_floor_dbfs: float | None = None,
) -> StateMachine:
    """Compose layer 2 over layer 1 over ``source``."""
    return StateMachine(
        config.turntable,
        build_signal(
            config, source, measure=measure, noise_floor_dbfs=noise_floor_dbfs
        ),
    )


def build_album(
    config: Config,
    machine: Turntable,
    collection: Collection,
    identifier: Identifier,
    events: EventOutlet,
    *,
    wall_clock: Callable[[], datetime] = utc_now,
) -> Stack:
    """Compose layer 3 and its peers over ``machine``.

    The pieces are built here rather than by each other, so that one place
    says what the stack is made of and a caller can hand any of them in
    already made. Each layer still *drives* the one below it: what changes
    is who does the constructing, not who does the reading.

    ``wall_clock`` is what stamps an event for the sinks, defaulted here and
    nowhere below, so a replay hands in a clock of its own once.
    """
    generation = SessionGeneration()
    playhead = Playhead()
    resolve = collection_resolver(collection, config.discogs.min_match_ratio)
    # Identification waits until the ring buffer holds a full clip of
    # music. Identifying at the playing transition would send mostly
    # pre-music audio (lead-in groove, needle drop).
    identify = IdentifyScheduler(
        config.audio,
        config.identify,
        identifier,
        clip=machine.clip,
        resolve=resolve,
        generation=generation,
    )
    held = HeldIdentification(collection, resolve=resolve, generation=generation)
    durations = DurationObserver(collection)
    reporter = PlaybackReporter(events, playhead, wall_clock=wall_clock)
    album = Album(
        config.identify,
        machine,
        playhead,
        identify,
        held,
        durations,
        reporter,
        generation,
    )
    return Stack(
        album=album,
        machine=machine,
        playhead=playhead,
        identify=identify,
        held=held,
        durations=durations,
        reporter=reporter,
        generation=generation,
    )


class Process:
    def __init__(self, source: AudioSource, album: Album, *, block_ms: int):
        self._block_ms = block_ms
        # Layer 1 owns the source's lifecycle; what is read here is its
        # health, which the layers pass through untouched.
        self._source = source
        self._album = album
        self._running = False

    def stop(self) -> None:
        self._running = False

    async def __aenter__(self) -> Self:
        """Enter the album, ready for the first :meth:`step`."""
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

    async def step(self, now: float) -> None:
        """The one step the loop and the replay both take: measure one block,
        act on it, and poll everything time-driven."""
        await self._album.step(now)

    async def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        pacer = _Pacer(self._block_ms / 1000.0)
        async with self:
            while self._running:
                await self.step(time.monotonic())
                if heartbeat is not None:
                    # Reached only after a step that measured a block and acted
                    # on it, which is what the watchdog requires.
                    heartbeat()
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
