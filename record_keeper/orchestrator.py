"""Wire the components and run the analysis/decision loop."""

from __future__ import annotations

import logging
import time

from .audio import frames_for
from .audio.capture import AudioSource
from .audio.levels import NoiseFloorTracker, rms_dbfs
from .audio.sampler import build_sample
from .catalog.discogs import Collection
from .config import Config
from .identify.acrcloud import AcrClient
from .models import State, Transition
from .notify.webhook import WebhookNotifier
from .state.machine import StateMachine
from .state.tracker import Tracker

log = logging.getLogger("record_keeper")

# States whose webhook payload carries a now-playing snapshot: the live context
# while playing/between tracks, and the last-known context once it pauses/ends.
_CONTEXT_STATES = {
    State.PLAYING,
    State.INTER_TRACK_SILENCE,
    State.RUN_OUT_GROOVE,
    State.STOPPED,
}
# Transitions into PLAYING from these states mean "fresh track, identify it".
_REIDENTIFY_FROM = {State.NEEDLE_DOWN, State.RUN_OUT_GROOVE, State.STOPPED, State.IDLE}


class Orchestrator:
    def __init__(
        self,
        config: Config,
        source: AudioSource,
        collection: Collection,
        acr: AcrClient,
        notifier: WebhookNotifier,
    ):
        self._config = config
        self._source = source
        self._collection = collection
        self._acr = acr
        self._notifier = notifier
        self._machine = StateMachine(config.state)
        self._tracker = Tracker()
        self._floor = NoiseFloorTracker(
            quiet_threshold_dbfs=config.state.silence_threshold_dbfs
        )
        self._running = False

    # -- identification -------------------------------------------------------

    def _identify(self, now: float) -> bool:
        """Sample, identify via ACR, and seed the tracker. Returns success."""
        wav = build_sample(self._source, seconds=self._config.audio.sample_seconds)
        ident = self._acr.identify(wav)
        if ident is None:
            log.info("ACR returned no match")
            return False
        if ident.score is not None and ident.score < self._config.acr.min_score:
            log.info("ACR match below min score (%s)", ident.score)
            return False
        match = self._collection.match(ident, self._config.discogs.match_threshold)
        if match is None:
            log.info("No collection match for %s — %s", ident.artist, ident.title)
            return False
        self._tracker.seed(match, ident, now=now)
        log.info(
            "Identified %s — %s (%s)",
            match.release.artist,
            match.track.title,
            match.track.position,
        )
        return True

    # -- per-transition handling ----------------------------------------------

    def _handle(self, transition: Transition, now: float) -> None:
        target = transition.next

        if target is State.PLAYING:
            if transition.prev is State.INTER_TRACK_SILENCE:
                # Expected resume: advance locally; re-identify only on divergence.
                if not self._tracker.advance_on_resume(now=now):
                    self._identify(now)
            elif transition.prev in _REIDENTIFY_FROM:
                self._identify(now)

        if target is State.IDLE:
            self._tracker.reset()

        self._emit(transition, now)

    def _emit(self, transition: Transition, now: float) -> None:
        target = transition.next
        if target in _CONTEXT_STATES:
            now_playing = self._tracker.current_snapshot(now=now)
        else:
            now_playing = None
        self._notifier.enqueue(transition, now_playing)
        log.info("%s -> %s", transition.prev.value, target.value)

    # -- run loop -------------------------------------------------------------

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        cfg = self._config
        block_frames = frames_for(cfg.audio.block_ms / 1000, self._source.samplerate)
        period = cfg.audio.block_ms / 1000.0

        self._source.start()
        self._notifier.start()
        self._running = True
        log.info("Record Keeper running (state=%s)", self._machine.state.value)
        try:
            while self._running:
                now = time.monotonic()
                frame = self._source.read_latest(block_frames)
                level = rms_dbfs(frame)
                floor = self._floor.update(level)
                transition = self._machine.step(
                    level, floor, now, at_end_of_side=self._tracker.at_end_of_side()
                )
                if transition is not None:
                    self._handle(transition, now)
                # Stop cleanly when a finite file source is exhausted.
                if self._source.finished:
                    log.info("Source exhausted; stopping")
                    break
                time.sleep(period)
        finally:
            self._running = False
            self._source.stop()
            self._notifier.stop()
