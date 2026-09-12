from __future__ import annotations

from types import TracebackType
from typing import Self

from .. import journal
from ..collection.collection import Readings
from ..collection.release import TrackRef, as_entry
from ..config import IdentifyConfig
from ..generation import SessionGeneration
from ..identify.identification import Identification, Refused, Unrecognized
from ..journal import entries
from .acceptance import Accepted, NotInCollection, Rejected, accept
from .duration_observer import DurationObserver
from .held_identification import HeldIdentification
from .holds import GapHold, RunOutHold
from .identify_scheduler import (
    GaveUp,
    Identified,
    IdentifyScheduler,
    PendingIdentify,
    Rejection,
    Retrying,
    Unidentified,
    Waiting,
)
from .playback_reporter import PlaybackReporter, StampedTransition
from .playhead import GapVerdict, Playhead, ResumeVerdict, Seeded, SilenceWindow
from .turntable import (
    SideExpectation,
    Turntable,
    TurntableState,
    TurntableTransition,
)

# Fewer than max_attempts: a held gap goes out uncorrected rather than minutes
# late, and a later match corrects it.
_ARBITRATION_MAX_ATTEMPTS = 3


class AlbumSession:
    def __init__(
        self,
        config: IdentifyConfig,
        machine: Turntable,
        playhead: Playhead,
        identify: IdentifyScheduler,
        held_identification: HeldIdentification,
        durations: DurationObserver,
        reporter: PlaybackReporter,
        generation: SessionGeneration,
    ):
        self._config = config
        self._machine = machine
        self._playhead = playhead
        self._identify = identify
        self._held_identification = held_identification
        self._durations = durations
        self._reporter = reporter
        self._gaps = GapHold(reporter)
        self._run_outs = RunOutHold()
        self._quiet_since: float | None = None
        self._last_quiet: SilenceWindow | None = None
        self._overrun_checked: TrackRef | None = None
        self._generation = generation

    @property
    def turntable_state(self) -> TurntableState:
        return self._machine.state

    async def _accept_identification(self, answer: Identified) -> Seeded | None:
        verdict = accept(
            answer,
            config=self._config,
            playhead=self._playhead.now_playing,
        )
        match verdict:
            case Accepted(readings=readings, ident=ident):
                return self._accept(readings, ident, answer.measured_at())
            case NotInCollection():
                self._held_identification.hold(answer, prefer=self._preferred_context())
                return None
            case Rejected():
                return None

    def _accept(self, readings: Readings, ident: Identification, now: float) -> Seeded:
        match = readings.likeliest
        self._generation.bump()
        self._held_identification.cancel()
        journal.identified(
            journal.NamedRelease(
                release_id=match.release.discogs_id,
                artist=match.release.artist,
                title=match.release.title,
                side=match.track.side,
                track_index=match.track.index,
            )
        )
        for candidate in readings.all:
            journal.write_once(
                candidate.release.discogs_id,
                entries.CollectionRelease(**as_entry(candidate.release)),
            )
        seeded = self._playhead.seed(readings, ident, now=now, quiet=self._last_quiet)
        journal.write(
            entries.IdentifyAccepted(
                release_id=match.release.discogs_id,
                artist=match.release.artist,
                position=match.track.position,
                title=match.track.title,
                confidence=ident.confidence,
                play_offset_ms=ident.play_offset_ms,
                sample_end_ms=ident.sample_end_ms,
            )
        )
        return seeded

    async def _settle_seed(self, now: float, seeded: Seeded) -> None:
        self._note_seed(seeded.previous)
        if await self._resolve_held_resume(now, seeded.previous):
            return
        if seeded.changed:
            await self._reporter.report_now_playing(
                now, corrects=seeded.previous is not None
            )
            return
        if seeded.previous is not None:
            self._playhead.mark_verified(seeded.previous)
        if seeded.duration_learned:
            # Not a correction, but the sinks held a track they could not time.
            await self._reporter.report_now_playing(now)

    async def _seed_from(self, answer: Identified, now: float) -> bool:
        seeded = await self._accept_identification(answer)
        if seeded is None:
            return False
        self._identify.stop_asking()
        await self._settle_seed(now, seeded)
        return True

    async def _apply_identify(self, now: float) -> None:
        answer = self._identify.take()
        if answer is None:
            return
        match answer:
            case Identified():
                if await self._seed_from(answer, now):
                    return
                rejection = self._identify.rejected(now)
            case Unidentified(outcome=Refused() as refusal):
                rejection = self._identify.refused(now, refusal)
            case Unidentified(outcome=outcome):
                # The other outcomes were journaled where they happened.
                if isinstance(outcome, Unrecognized):
                    journal.write(entries.IdentifyNoMatch(attempt=answer.attempt + 1))
                rejection = self._identify.rejected(now)
        await self._flush_gap_unless_arbitrating(now, rejection)

    async def _flush_gap_unless_arbitrating(
        self, now: float, rejection: Rejection | None
    ) -> None:
        match rejection:
            case Retrying(attempts=attempts):
                if attempts >= _ARBITRATION_MAX_ATTEMPTS:
                    await self._gaps.flush(now)
            case GaveUp():
                journal.unidentified()
                await self._gaps.flush(now)
            case Waiting():
                await self._gaps.flush(now)
            case None:
                pass

    def _check_overrun(self, now: float) -> None:
        if (
            self._machine.state is not TurntableState.PLAYING
            or self._identify.pending is not None
        ):
            return
        now_playing = self._playhead.now_playing
        if now_playing is None or now_playing.duration_ms is None:
            return
        key = self._playhead.context()
        if self._overrun_checked == key:
            return
        overrun_ms = self._config.max_overrun_s * 1000
        if self._playhead.playhead_ms(now=now) > now_playing.duration_ms + overrun_ms:
            journal.write(
                entries.PlayheadOverrun(
                    position=now_playing.track.position,
                    title=now_playing.track.title,
                    playhead_ms=self._playhead.playhead_ms(now=now),
                    duration_ms=now_playing.duration_ms,
                    overrun_s=self._config.max_overrun_s,
                )
            )
            self._overrun_checked = key
            # The ring already holds music, so the usual clip_s wait is skipped.
            self._identify.schedule(now, "overrun", delay=0)

    async def _apply_new_releases(self, now: float) -> None:
        answer = self._held_identification.take()
        if answer is not None:
            await self._seed_from(answer, now)

    def _note_seed(self, context_before: TrackRef | None) -> None:
        now_playing = self._playhead.now_playing
        if self._playhead.context() == context_before:
            self._durations.reanchor(now_playing)
            return
        if context_before is not None and now_playing is not None:
            # Closed at the new track's anchor rather than the held gap's onset,
            # which a quiet tail's false gaps drag early.
            self._durations.finish_at(now_playing.started_at, self._playhead.context())
        self._durations.start(now_playing)

    async def _handle(self, transition: TurntableTransition, now: float) -> None:
        target = transition.next

        if transition.prev is TurntableState.IDLE:
            journal.playback_began()

        if target is TurntableState.PLAYING:
            self._identify.defer(now)

        if (
            target is TurntableState.SILENCE
            and transition.prev is TurntableState.PLAYING
        ):
            self._hold_gap(transition, now)
            return

        if (
            target is TurntableState.PLAYING
            and transition.prev is TurntableState.SILENCE
        ):
            await self._resume_from_gap(transition, now)
            return

        if target is TurntableState.RUN_OUT_GROOVE:
            self._hold_run_out(transition, now)
            return

        if transition.prev is TurntableState.RUN_OUT_GROOVE and (
            await self._settle_held_run_out(target, now)
        ):
            return

        await self._begin_or_end_playback(transition, now)

    async def _begin_or_end_playback(
        self, transition: TurntableTransition, now: float
    ) -> None:
        target = transition.next
        await self._gaps.flush(now)
        if target is TurntableState.PLAYING:
            self._identify.schedule(now, "needle_down")
        else:
            self._identify.abandon("playback_ended")
            self._durations.discard()

        # Stamped before the playhead is reset: only it can say the side and
        # the record are over.
        observed = self._reporter.observe(transition, now)

        if target is TurntableState.IDLE:
            self._forget_current_record()
            journal.playback_ended(
                played=transition.prev is not TurntableState.NEEDLE_DOWN
            )

        await self._reporter.emit(observed, now)

    def _forget_current_record(self) -> None:
        journal.write(entries.PlayheadReset())
        self._playhead.reset()
        self._generation.bump()
        self._overrun_checked = None
        self._quiet_since = None
        self._last_quiet = None

    def _hold_gap(self, transition: TurntableTransition, now: float) -> None:
        if not self._gaps.holding:
            self._quiet_since = now
            self._gaps.hold(
                self._reporter.observe(transition, now),
                interrupted=self._identify.interrupt("gap"),
            )
            return
        self._gaps.hold(self._reporter.observe(transition, now), interrupted=None)

    async def _resume_from_gap(
        self, transition: TurntableTransition, now: float
    ) -> None:
        holding = self._gaps.holding
        interrupted = self._gaps.take_interrupted()
        self._close_quiet_window(now, onset=transition.music_since)
        resume = self._advance_playhead(now)
        if holding:
            if resume.gap is GapVerdict.UNDECIDED:
                self._hold_for_arbitration(transition, resume, now)
                return
            if resume.gap is GapVerdict.SPURIOUS:
                self._suppress_spurious_gap(resume, interrupted, now)
                return
        if resume.advanced:
            self._advance_span(now)
        await self._gaps.flush(now)
        if resume.gap is GapVerdict.REAL and resume.ask is not None:
            self._identify.schedule(now, resume.ask)
        await self._reporter.report(transition, now)

    def _close_quiet_window(self, now: float, *, onset: float | None) -> None:
        if self._quiet_since is None:
            return
        self._last_quiet = SilenceWindow(
            since=self._quiet_since, until=now if onset is None else onset
        )
        self._quiet_since = None

    def _advance_span(self, now: float) -> None:
        gap_began_at = self._gaps.began_at
        self._durations.finish_at(
            now if gap_began_at is None else gap_began_at, self._playhead.context()
        )
        self._durations.start(self._playhead.now_playing)

    def _advance_playhead(self, now: float) -> ResumeVerdict:
        before = self._playhead.now_playing
        playhead_ms = self._playhead.playhead_ms(now=now)
        resume = self._playhead.resume(now=now)
        journal.write(
            entries.PlayheadResume(
                gap=resume.gap.name.lower(),
                advanced=resume.advanced,
                ask=resume.ask,
                playhead_ms=playhead_ms,
                duration_ms=before.duration_ms if before else None,
            )
        )
        return resume

    def _hold_for_arbitration(
        self, transition: TurntableTransition, resume: ResumeVerdict, now: float
    ) -> None:
        self._gaps.arbitrate(self._reporter.observe(transition, now))
        if resume.ask is not None and self._identify.pending is None:
            self._identify.schedule(now, resume.ask)

    def _suppress_spurious_gap(
        self, resume: ResumeVerdict, interrupted: PendingIdentify | None, now: float
    ) -> None:
        self._gaps.suppress()
        if resume.ask is not None:
            self._identify.schedule(now, resume.ask)
        elif interrupted is not None:
            self._identify.resume(now, interrupted)

    async def _resolve_held_resume(
        self, now: float, context_before: TrackRef | None
    ) -> bool:
        """True where the held gap and resume went out. A spurious pair is
        dropped, so the context change goes out as a playing update."""
        gap_began_at = self._gaps.began_at
        if not self._gaps.arbitrating or gap_began_at is None:
            return False
        if context_before is not None:
            spurious = self._playhead.context() == context_before
        else:
            now_playing = self._playhead.now_playing
            spurious = (
                now_playing is not None and now_playing.started_at <= gap_began_at
            )
        if spurious:
            self._gaps.suppress(held=True)
            return False
        if context_before is not None:
            self._playhead.mark_verified(self._playhead.context())
        await self._gaps.flush(now)
        return True

    def _hold_run_out(self, transition: TurntableTransition, now: float) -> None:
        self._run_outs.hold(self._reporter.observe(transition, now))

    async def _settle_held_run_out(self, target: TurntableState, now: float) -> bool:
        """True where the move reverted the run-out, so it means nothing else."""
        if not self._run_outs.holding:
            return False
        if target is TurntableState.PLAYING:
            self._run_outs.suppress()
            return True
        await self._confirm_run_out(self._run_outs.take(), now)
        return False

    async def _poll_run_out(self, now: float) -> None:
        run_out = self._run_outs.take_confirmed(now)
        if run_out is None:
            return
        await self._confirm_run_out(run_out, now)
        self._identify.abandon("run_out")

    async def _confirm_run_out(
        self, run_out: StampedTransition | None, now: float
    ) -> None:
        if run_out is None:
            return
        # The gap ended the side whatever the playhead said when the quiet
        # began: a duration running long leaves the playhead short of the end.
        await self._gaps.flush(now, side_ended=True)
        await self._reporter.emit(run_out, now)
        self._durations.discard()

    def _preferred_context(self) -> TrackRef | None:
        if self._gaps.arbitrating:
            return self._playhead.next_track_ref()
        return self._playhead.context()

    async def step(self, now: float) -> None:
        transition = self._machine.step(
            now,
            expect=SideExpectation(
                at_end_of_side=self._playhead.at_end_of_side(now=now),
                near_track_end=self._playhead.near_track_end(now=now),
            ),
        )
        if transition is not None:
            await self._handle(transition, now)
        playing = self._machine.state is TurntableState.PLAYING
        await self._apply_identify(now)
        await self._identify.poll(
            now, playing=playing, prefer=self._preferred_context()
        )
        await self._apply_new_releases(now)
        await self._held_identification.poll()
        self._check_overrun(now)
        await self._poll_run_out(now)

    async def __aenter__(self) -> Self:
        self._machine.start()
        journal.write(entries.ProcessRunning(state=self._machine.state.value))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._identify.aclose()
        await self._held_identification.aclose()
        self._machine.flush()
        self._machine.stop()
