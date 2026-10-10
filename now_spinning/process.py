from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Self, TypeVar

from . import journal
from .analyze.album_session import AlbumSession
from .analyze.audio_signal import AudioSourceSignal, LevelTrace, coarsen_after_s
from .analyze.duration_observer import DurationObserver
from .analyze.held_identification import HeldIdentification
from .analyze.identify_scheduler import IdentifyScheduler
from .analyze.playback_reporter import PlaybackReporter
from .analyze.playhead import Playhead
from .analyze.resolve import resolver_over
from .analyze.turntable import SignalTurntable, Turntable
from .audio import Pcm
from .audio.levels import band_rms_dbfs
from .audio.source import AudioSource, AudioStalledError
from .clock import utc_now
from .collection.collection import Collection
from .config import Config
from .generation import SessionGeneration
from .identify.identification import Identifier
from .journal import entries
from .playback import EventOutlet


def build_turntable(
    config: Config,
    audio_source: AudioSource,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    noise_floor_dbfs: float | None = None,
) -> SignalTurntable:
    return SignalTurntable(
        config.turntable,
        build_signal(
            config, audio_source, measure=measure, noise_floor_dbfs=noise_floor_dbfs
        ),
    )


def build_signal(
    config: Config,
    audio_source: AudioSource,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    noise_floor_dbfs: float | None = None,
) -> AudioSourceSignal:
    return AudioSourceSignal(
        config.audio,
        config.turntable,
        audio_source,
        level_trace=LevelTrace(
            levels=config.journal.levels,
            block_ms=config.audio.block_ms,
            idle_period_s=config.journal.idle_level_period_s,
            coarsen_after_s=coarsen_after_s(config.turntable),
        ),
        measure=measure,
        noise_floor_dbfs=noise_floor_dbfs,
    )


@dataclass(frozen=True)
class AnalysisStack:
    album_session: AlbumSession
    playhead: Playhead
    identify_scheduler: IdentifyScheduler
    held_identification: HeldIdentification
    session_generation: SessionGeneration


def build_album_session(
    config: Config,
    turntable: Turntable,
    collection: Collection,
    identifier: Identifier,
    event_outlet: EventOutlet,
    *,
    wall_clock: Callable[[], datetime] = utc_now,
) -> AnalysisStack:
    session_generation = SessionGeneration()
    playhead = Playhead()
    resolve = resolver_over(collection, config.discogs.min_match_ratio)
    identify_scheduler = IdentifyScheduler(
        config.audio,
        config.identify,
        identifier,
        make_clip=turntable.clip,
        resolve=resolve,
        session_generation=session_generation,
    )
    held_identification = HeldIdentification(
        collection, resolve=resolve, session_generation=session_generation
    )
    duration_observer = DurationObserver(collection)
    playback_reporter = PlaybackReporter(event_outlet, playhead, wall_clock=wall_clock)
    album_session = AlbumSession(
        config.identify,
        turntable,
        playhead,
        identify_scheduler,
        held_identification,
        duration_observer,
        playback_reporter,
        session_generation,
    )
    return AnalysisStack(
        album_session=album_session,
        playhead=playhead,
        identify_scheduler=identify_scheduler,
        held_identification=held_identification,
        session_generation=session_generation,
    )


class Process:
    def __init__(
        self, audio_source: AudioSource, album_session: AlbumSession, *, block_ms: int
    ):
        self._block_ms = block_ms
        self._audio_source = audio_source
        self._album_session = album_session
        self._exit_stack = AsyncExitStack()
        self._running = False
        self._stop_requested = False

    def stop(self) -> None:
        """Stops the loop, or keeps one asked for before the loop began from
        starting."""
        self._stop_requested = True
        self._running = False

    async def __aenter__(self) -> Self:
        async with AsyncExitStack() as exit_stack:
            await exit_stack.enter_async_context(self._audio_source)
            await exit_stack.enter_async_context(self._album_session)
            self._exit_stack = exit_stack.pop_all()
        self._running = not self._stop_requested
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._running = False
        await self._exit_stack.__aexit__(exc_type, exc_value, traceback)

    async def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        async with self:
            block_pacer = _BlockPacer(self._block_ms / 1000.0)
            while self._running:
                await self.step(time.monotonic())
                if heartbeat is not None:
                    # After the step, so a ping proves a block was measured.
                    heartbeat()
                if self._audio_source.stalled:
                    raise AudioStalledError("no audio from the capture device")
                if self._audio_source.finished:
                    journal.write(entries.SourceExhausted())
                    break
                await block_pacer.wait_for_next_block()

    async def step(self, now: float) -> None:
        await self._album_session.step(now)


class _BlockPacer:
    """The cadence is taken from the end of the first step, because the
    first step is where the capture opens and the first block arrives, which
    takes seconds on a Pi and is not the loop falling behind."""

    def __init__(self, period_s: float):
        self._period_s = period_s
        self._deadline: float | None = None
        self._report_behind_at = 0.0

    async def wait_for_next_block(self) -> None:
        # Sleeping to a running deadline rather than for a period keeps the
        # loop on the audio's cadence. Sleeping a period after each step would
        # cost a period plus the step, every block.
        if self._deadline is None:
            self._deadline = time.monotonic()
        self._deadline += self._period_s
        behind = time.monotonic() - self._deadline
        if behind > self._period_s:
            # Catching up would only re-read audio already analyzed.
            self._report_behind(behind)
            self._deadline = time.monotonic()
        # Sleep even for zero: a loop that never yields starves the tasks it
        # started.
        await asyncio.sleep(max(0.0, -behind))

    def _report_behind(self, behind: float) -> None:
        if time.monotonic() < self._report_behind_at:
            return
        journal.write(entries.LoopBehind(behind_s=behind))
        self._report_behind_at = time.monotonic() + _LOOP_BEHIND_REPORT_S


_LOOP_BEHIND_REPORT_S = 60.0
_T = TypeVar("_T")


class StopRequest:
    """A stop asked for at any point in a process's life: during the startup
    work before there is a process to stop, and after."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._process: Process | None = None

    def request(self) -> None:
        self._event.set()
        if self._process is not None:
            self._process.stop()

    def attach(self, process: Process) -> None:
        self._process = process
        if self.requested:
            process.stop()

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    async def unless_requested(self, work: Awaitable[_T]) -> _T | None:
        """Awaits ``work``, or cancels it and answers None once a stop is
        requested."""
        task = asyncio.ensure_future(work)
        stop = asyncio.ensure_future(self._event.wait())
        try:
            await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
        if task.done():
            return task.result()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return None
