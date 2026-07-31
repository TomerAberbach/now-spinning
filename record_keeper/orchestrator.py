"""Wire the components and run the analysis/decision loop.

The analysis itself belongs to the three layers under ``events``; what is
here is the loop that steps them on the audio's own cadence, the composition
root that builds them, and the conditions only the loop can detect: a source
that has stopped delivering, and a loop that has fallen behind the audio.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from . import journal
from .audio.capture import AudioSource, AudioStalled
from .catalog.discogs import Collection
from .catalog.durations import DurationCache
from .catalog.refresh import CollectionRefresher
from .config import Config
from .events.album import Album
from .identify.scheduler import Identifier
from .journal import records
from .journal.segments import Segmenter
from .notify.sinks import EventDispatcher

# How often a growing dropped-block count is worth another journal record.
# PortAudio can only count over/underruns on its callback thread, and they are
# the signal a USB interface, cable or power supply is on its way out. A
# failing one drops blocks continuously, though, so the count is reported at a
# cadence rather than per block.
_OVERRUN_REPORT_INTERVAL_S = 60.0

# How often a loop that stays behind is journaled. The first record goes out
# at once. After that it is a symptom report, not a per-block counter.
_LOOP_BEHIND_REPORT_S = 60.0


class Orchestrator:
    def __init__(
        self,
        config: Config,
        source: AudioSource,
        collection: Collection,
        acr: Identifier,
        events: EventDispatcher,
        durations: DurationCache | None = None,
        refresher: CollectionRefresher | None = None,
        segments: Segmenter | None = None,
    ):
        self._config = config
        self._album = Album(
            config,
            source,
            collection,
            acr,
            events,
            durations=durations,
            refresher=refresher,
            segments=segments,
        )
        self._running = False
        # The dropped-block count last journaled, and when.
        self._overruns_reported = 0
        self._overruns_reported_at = 0.0

    # -- run loop -------------------------------------------------------------

    def _report_overruns(self, now: float) -> None:
        """Journal the source's dropped-block count while it keeps growing."""
        total = self._album.overruns
        if total == self._overruns_reported:
            return
        if now - self._overruns_reported_at < _OVERRUN_REPORT_INTERVAL_S:
            return
        journal.write(
            records.AudioOverruns(
                total=total, since_last=total - self._overruns_reported
            )
        )
        self._overruns_reported = total
        self._overruns_reported_at = now

    def stop(self) -> None:
        self._running = False

    async def begin(self) -> None:
        """Open the source and the sinks, ready for the first :meth:`step`."""
        await self._album.begin()
        self._running = True

    async def end(self) -> None:
        """Close what :meth:`begin` opened."""
        self._running = False
        await self._album.end()

    async def step(
        self, now: float, *, heartbeat: Callable[[], None] | None = None
    ) -> None:
        """Measure one block, act on it, and poll everything time-driven."""
        await self._album.step(now)
        if heartbeat is not None:
            # Reached only by a step that measured a frame and acted on it,
            # which is what the service manager's watchdog requires.
            heartbeat()
        self._report_overruns(now)

    async def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        period = self._config.audio.block_ms / 1000.0
        await self.begin()
        deadline = time.monotonic()
        report_behind_at = 0.0
        try:
            while self._running:
                await self.step(time.monotonic(), heartbeat=heartbeat)
                # A device that stopped delivering leaves the ring holding its
                # last audio forever, which reads as a record frozen mid-state.
                # Nothing in-process can revive it, so fail loudly and let the
                # service manager restart with a fresh stream.
                if self._album.stalled:
                    raise AudioStalled("no audio from the capture device")
                # Stop cleanly when a finite file source is exhausted.
                if self._album.finished:
                    journal.write(records.SourceExhausted())
                    break
                # Sleep to the next frame's deadline rather than for a whole
                # period: sleeping a full period after the work means every
                # frame costs a period plus however long the frame took, so
                # the loop always runs slower than the audio it is measuring.
                deadline += period
                behind = time.monotonic() - deadline
                if behind > period:
                    # A busy Pi put the loop well behind. Catching up would only
                    # re-read audio already analyzed, so pick the cadence up
                    # again from here. Journaled because a loop that skips
                    # blocks is a loop that can miss an inter-track gap, and
                    # nothing else in a session would show it. Rationed,
                    # though: a Pi loaded enough to stay behind is behind on
                    # every block, and a warning per block is a write and a
                    # terminal line making the loop later still.
                    if time.monotonic() >= report_behind_at:
                        journal.write(records.LoopBehind(behind_s=behind))
                        report_behind_at = time.monotonic() + _LOOP_BEHIND_REPORT_S
                    deadline = time.monotonic()
                # Always yield, even with nothing left to wait for: a loop
                # that only ever runs its own step never lets the tasks it
                # started (the identify, the sinks) run at all.
                await asyncio.sleep(max(0.0, -behind))
        finally:
            await self.end()
