from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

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
from .collection.collection import Collection
from .config import Config
from .generation import SessionGeneration
from .identify.identification import Identifier
from .journal import entries
from .playback import EventOutlet


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class AnalysisStack:
    album: AlbumSession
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


def build_turntable(
    config: Config,
    source: AudioSource,
    *,
    measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    noise_floor_dbfs: float | None = None,
) -> SignalTurntable:
    return SignalTurntable(
        config.turntable,
        build_signal(
            config, source, measure=measure, noise_floor_dbfs=noise_floor_dbfs
        ),
    )


def build_album_session(
    config: Config,
    machine: Turntable,
    collection: Collection,
    identifier: Identifier,
    events: EventOutlet,
    *,
    wall_clock: Callable[[], datetime] = utc_now,
) -> AnalysisStack:
    generation = SessionGeneration()
    playhead = Playhead()
    resolve = resolver_over(collection, config.discogs.min_match_ratio)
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
    album = AlbumSession(
        config.identify,
        machine,
        playhead,
        identify,
        held,
        durations,
        reporter,
        generation,
    )
    return AnalysisStack(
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
    def __init__(self, source: AudioSource, album: AlbumSession, *, block_ms: int):
        self._block_ms = block_ms
        self._source = source
        self._album = album
        self._running = False

    def stop(self) -> None:
        self._running = False

    async def __aenter__(self) -> Self:
        await self._album.__aenter__()
        self._running = True
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._running = False
        await self._album.__aexit__(exc_type, exc_value, traceback)

    async def step(self, now: float) -> None:
        await self._album.step(now)

    async def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        pacer = _BlockPacer(self._block_ms / 1000.0)
        async with self:
            while self._running:
                await self.step(time.monotonic())
                if heartbeat is not None:
                    # After the step, so a ping proves a block was measured.
                    heartbeat()
                if self._source.stalled:
                    raise AudioStalledError("no audio from the capture device")
                if self._source.finished:
                    journal.write(entries.SourceExhausted())
                    break
                await pacer.wait_for_next_block()


class _BlockPacer:
    def __init__(self, period_s: float):
        self._period_s = period_s
        self._deadline = time.monotonic()
        self._report_behind_at = 0.0

    async def wait_for_next_block(self) -> None:
        # Sleeping to a running deadline rather than for a period keeps the
        # loop on the audio's cadence. Sleeping a period after each step would
        # cost a period plus the step, every block.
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
