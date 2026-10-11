from __future__ import annotations

from dataclasses import dataclass, replace
from types import TracebackType
from typing import Self

from .. import journal
from ..collection.release import TrackRef, as_entry
from ..config import IdentifyConfig
from ..generation import SessionGeneration
from ..identify.identification import Refused, Unrecognized
from ..journal import entries
from .acceptance import Accepted, NotInCollection, Rejected, accept
from .duration_observer import DurationObserver, at_the_music
from .held_identification import HeldIdentification
from .holds import ConfirmedRunOut, GapHold, HeldRunOut, RunOutHold
from .identify_scheduler import (
    GaveUp,
    Identified,
    IdentifyScheduler,
    NextAttempt,
    PendingIdentify,
    Rejection,
    ScheduleReason,
    Unidentified,
)
from .playback_reporter import PlaybackReporter, StampedTransition
from .playhead import (
    GapVerdict,
    Playhead,
    PlayheadAsk,
    ResumeVerdict,
    Seeded,
    SilenceWindow,
)
from .turntable import (
    SideExpectation,
    Turntable,
    TurntableState,
    TurntableTransition,
)


class AlbumSession:
    def __init__(
        self,
        identify_config: IdentifyConfig,
        turntable: Turntable,
        playhead: Playhead,
        identify_scheduler: IdentifyScheduler,
        held_identification: HeldIdentification,
        duration_observer: DurationObserver,
        playback_reporter: PlaybackReporter,
        session_generation: SessionGeneration,
    ):
        self._identify_config = identify_config
        self._turntable = turntable
        self._playhead = playhead
        self._identify_scheduler = identify_scheduler
        self._held_identification = held_identification
        self._duration_observer = duration_observer
        self._playback_reporter = playback_reporter
        self._gap_hold = GapHold(playback_reporter)
        self._run_out_hold = RunOutHold()
        # Where the quiet a resume ends began.
        self._left_playing_at: float | None = None
        self._music: _Music | None = None
        self._playback: _JournaledPlayback | None = None
        # The first quiet since the tracked track's span began that no resume
        # settled as a rest inside it: what a track change is measured
        # against. A quiet after it is a rest in whichever track follows.
        self._boundary_quiet: SilenceWindow | None = None
        self._advanced_onto: _AdvancedOnto | None = None
        self._overrun_checked_track_ref: TrackRef | None = None
        self._session_generation = session_generation

    @property
    def turntable_state(self) -> TurntableState:
        return self._turntable.state

    async def step(self, now: float) -> None:
        transition = self._turntable.step(
            now,
            side_expectation=SideExpectation(
                at_end_of_side=self._playhead.at_end_of_side(now=now),
                near_track_end=self._playhead.near_track_end(now=now),
            ),
            before_journaled=lambda transition: self._divide_journal(transition, now),
        )
        if transition is not None:
            await self._handle(transition, now)
        await self._apply_identify(now)
        await self._identify_scheduler.poll(
            now,
            music_since=None if self._music is None else self._music.since,
            preferred_track_ref=self._preferred_track_ref(),
        )
        await self._apply_new_releases(now)
        await self._held_identification.poll()
        self._check_overrun(now)
        await self._poll_run_out(now)

    def _divide_journal(self, transition: TurntableTransition, now: float) -> None:
        """Opens a playback's hold before the needle drop is journaled, so
        the drop goes to whichever file what plays next settles on."""
        if _redropped(transition) or self._resumed_after_run_out(transition):
            # What the record before leaves behind goes into its own file.
            self._forget_current_record()
            self._end_journaled_playback(transition)
        elif transition.from_state is not TurntableState.IDLE:
            return
        journal.playback_began()
        self._playback = _JournaledPlayback(
            needle_down_at=now,
            submissions_at_drop=self._identify_scheduler.submissions,
        )

    def _resumed_after_run_out(self, transition: TurntableTransition) -> bool:
        """Music after a confirmed run-out is a playback boundary like a
        re-drop: the side is over, and what plays may be another record."""
        return (
            transition.to_state is TurntableState.PLAYING
            and self._run_out_hold.confirmed
        )

    def _end_journaled_playback(self, transition: TurntableTransition) -> None:
        """A playback that ended before anything was asked of it stays in
        the open file like a false start: nothing could have named it."""
        playback = self._playback
        asked = (
            playback is not None
            and self._identify_scheduler.submissions > playback.submissions_at_drop
        )
        journal.playback_ended(
            played=asked and transition.from_state is not TurntableState.NEEDLE_DOWN
        )

    async def _handle(self, transition: TurntableTransition, now: float) -> None:
        to_state = transition.to_state
        if transition.from_state is TurntableState.PLAYING:
            self._left_playing_at = now
        self._music = self._music_begun_by(transition, now)
        if self._music is not None:
            self._identify_scheduler.defer(now)

        if (
            to_state is TurntableState.SILENCE
            and transition.from_state is TurntableState.PLAYING
        ):
            self._hold_gap(transition, now)
            return

        if (
            to_state is TurntableState.PLAYING
            and transition.from_state is TurntableState.SILENCE
        ):
            await self._resume_from_gap(transition, now)
            return

        if to_state is TurntableState.RUN_OUT:
            self._hold_run_out(transition, now)
            return

        if transition.from_state is TurntableState.RUN_OUT and (
            await self._leave_run_out(transition, now)
        ):
            return

        await self._begin_or_end_playback(transition, now)

    def _music_begun_by(
        self, transition: TurntableTransition, now: float
    ) -> _Music | None:
        """None for a transition to anything but playing."""
        if transition.to_state is not TurntableState.PLAYING:
            return None
        music_since = now if transition.music_since is None else transition.music_since
        return _Music(since=music_since, led_in=self._led_in(transition, music_since))

    def _led_in(self, transition: TurntableTransition, music_since: float) -> bool:
        if transition.from_state is not TurntableState.NEEDLE_DOWN:
            return True
        return (
            self._playback is not None
            and music_since - self._playback.needle_down_at >= _MIN_LEAD_IN_S
        )

    def _hold_gap(self, transition: TurntableTransition, now: float) -> None:
        if self._gap_hold.holding:
            self._gap_hold.continue_hold()
            return
        self._gap_hold.hold(
            self._playback_reporter.stamp(transition, now),
            interrupted_identify=self._identify_scheduler.interrupt(ScheduleReason.GAP),
        )

    def _hold_run_out(self, transition: TurntableTransition, now: float) -> None:
        self._run_out_hold.hold(self._playback_reporter.stamp(transition, now))

    async def _leave_run_out(self, transition: TurntableTransition, now: float) -> bool:
        """True where the move reverted the run-out, so it means nothing else."""
        if transition.to_state is not TurntableState.PLAYING:
            held = self._run_out_hold.settle()
            if held is not None:
                await self._confirm_run_out(held)
            return False
        match self._run_out_hold.resume():
            case HeldRunOut():
                # A gap held before the run-out is what this resume settles,
                # or the next gap would continue it and one resume would
                # cover two boundaries.
                if self._gap_hold.holding:
                    await self._resume_from_gap(transition, now)
                return True
            case ConfirmedRunOut(stamped=stamped):
                await self._playback_reporter.begin_after_run_out(stamped)
            case None:
                pass
        return False

    async def _resume_from_gap(
        self, transition: TurntableTransition, now: float
    ) -> None:
        holding = self._gap_hold.holding
        interrupted_identify = self._gap_hold.take_interrupted()
        quiet = self._quiet_before(transition, now)
        if self._playhead.settle_readings():
            # Given up on telling the readings apart: the likeliest stands,
            # and the sinks were told it was one of several. Reported before
            # the playhead moves, so the correction names the track they hold.
            self._name_journal_if_settled()
            await self._playback_reporter.report_now_playing(now, corrects=True)
        resume_verdict = self._advance_playhead(now, transition)
        self._record_boundary_quiet(quiet, resume_verdict)
        if holding:
            if resume_verdict.gap is GapVerdict.UNDECIDED:
                await self._hold_for_arbitration(
                    transition, resume_verdict, interrupted_identify, now
                )
                return
            if resume_verdict.gap is GapVerdict.SPURIOUS:
                await self._drop_spurious_gap(resume_verdict, interrupted_identify, now)
                return
        if resume_verdict.advanced:
            self._advance_span(now, quiet)
        await self._gap_hold.flush()
        if resume_verdict.ask is not None and (
            resume_verdict.gap is GapVerdict.REAL
            or self._identify_scheduler.pending_identify is None
        ):
            # A spurious gap the hold already let go of still asks.
            self._identify_scheduler.schedule(now, resume_verdict.ask)
        await self._playback_reporter.report(transition, now)

    def _quiet_before(
        self, transition: TurntableTransition, now: float
    ) -> SilenceWindow | None:
        if self._left_playing_at is None:
            return None
        return SilenceWindow(
            since=self._left_playing_at,
            until=now if transition.music_since is None else transition.music_since,
        )

    def _advance_playhead(
        self, now: float, transition: TurntableTransition
    ) -> ResumeVerdict:
        now_playing_before = self._playhead.now_playing
        offset_ms = self._playhead.offset_ms(now=now)
        resume_verdict = self._playhead.resume(
            now=now, music_since=transition.music_since
        )
        if (
            transition.at_the_floor
            and resume_verdict.gap is GapVerdict.SPURIOUS
            and resume_verdict.ask is None
        ):
            # The needle was lifted and put down again, maybe elsewhere.
            resume_verdict = replace(resume_verdict, ask=PlayheadAsk.VERIFY)
        now_playing = self._playhead.now_playing
        journal.write(
            entries.PlayheadResume(
                gap=resume_verdict.gap.name.lower(),
                advanced=resume_verdict.advanced,
                ask=resume_verdict.ask,
                offset_ms=offset_ms,
                duration_ms=(
                    now_playing_before.duration_ms if now_playing_before else None
                ),
                release_id=now_playing.release.discogs_id if now_playing else None,
                position=now_playing.track.position if now_playing else None,
            )
        )
        return resume_verdict

    def _record_boundary_quiet(
        self, quiet: SilenceWindow | None, resume_verdict: ResumeVerdict
    ) -> None:
        """A quiet the resume judged spurious with nothing left to ask is a
        rest inside the track. Any other may be where the track ended, and
        the first such since its span began is what the next track's anchor
        is measured against."""
        if quiet is None or self._boundary_quiet is not None:
            return
        if resume_verdict.gap is GapVerdict.SPURIOUS and resume_verdict.ask is None:
            return
        self._boundary_quiet = quiet

    async def _hold_for_arbitration(
        self,
        transition: TurntableTransition,
        resume_verdict: ResumeVerdict,
        interrupted_identify: PendingIdentify | None,
        now: float,
    ) -> None:
        self._gap_hold.arbitrate(self._playback_reporter.stamp(transition, now))
        if resume_verdict.ask is not None:
            await self._ask_after_interrupt(
                now, resume_verdict.ask, interrupted_identify
            )

    async def _drop_spurious_gap(
        self,
        resume_verdict: ResumeVerdict,
        interrupted_identify: PendingIdentify | None,
        now: float,
    ) -> None:
        self._gap_hold.drop()
        if resume_verdict.ask is not None:
            await self._ask_after_interrupt(
                now, resume_verdict.ask, interrupted_identify
            )
        elif interrupted_identify is not None:
            await self._flush_gap_unless_arbitrating(
                self._identify_scheduler.resume(now, interrupted_identify)
            )

    async def _ask_after_interrupt(
        self,
        now: float,
        ask: PlayheadAsk,
        interrupted_identify: PendingIdentify | None,
    ) -> None:
        """The attempts an interrupted identification spent still count, or
        a track flapping in and out of quiet would ask without bound. One
        still scheduled keeps its schedule: a gap continued while holding
        never interrupted it."""
        if interrupted_identify is not None:
            await self._flush_gap_unless_arbitrating(
                self._identify_scheduler.resume(now, interrupted_identify, ask),
            )
        elif self._identify_scheduler.pending_identify is None:
            self._identify_scheduler.schedule(now, ask)

    def _advance_span(self, now: float, quiet: SilenceWindow | None) -> None:
        # Closed where the advance anchored the next track, the music after
        # the quiet, as a seed closes at the next track's anchor. The quiet
        # advanced across is the one that ended the track before, wherever
        # the held gap began.
        self._duration_observer.finish_at(
            now if quiet is None else quiet.until, self._playhead.track_ref()
        )
        self._duration_observer.start(
            self._playhead.now_playing,
            quiet_before_at=None if quiet is None else quiet.since,
        )
        self._boundary_quiet = None
        track_ref = self._playhead.track_ref()
        self._advanced_onto = (
            None
            if quiet is None or track_ref is None
            else _AdvancedOnto(track_ref, quiet)
        )

    async def _begin_or_end_playback(
        self, transition: TurntableTransition, now: float
    ) -> None:
        to_state = transition.to_state
        await self._gap_hold.flush()
        if to_state is TurntableState.PLAYING:
            self._identify_scheduler.schedule(now, ScheduleReason.NEEDLE_DOWN)
        else:
            self._identify_scheduler.abandon(ScheduleReason.PLAYBACK_ENDED)
            self._duration_observer.discard()

        # Stamped before the playhead is reset: only it can say the side and
        # the record are over.
        stamped = self._playback_reporter.stamp(transition, now)

        if to_state is TurntableState.IDLE:
            self._forget_current_record()
            self._end_journaled_playback(transition)

        await self._playback_reporter.emit(stamped)

    def _forget_current_record(self) -> None:
        journal.write(entries.PlayheadReset())
        self._playhead.reset()
        self._session_generation.bump()
        self._held_identification.cancel()
        self._overrun_checked_track_ref = None
        self._boundary_quiet = None
        self._advanced_onto = None

    async def _apply_identify(self, now: float) -> None:
        answer = self._identify_scheduler.take()
        if answer is None:
            return
        match answer:
            case Identified():
                if await self._seed_from(answer, now):
                    return
                rejection = self._identify_scheduler.rejected(now)
            case Unidentified(outcome=Refused() as refused):
                if self._identify_scheduler.refused(now, refused):
                    await self._gap_hold.flush()
                return
            case Unidentified(outcome=outcome):
                # The other outcomes were journaled where they happened.
                if isinstance(outcome, Unrecognized):
                    journal.write(entries.IdentifyNoMatch(attempt=answer.attempt + 1))
                rejection = self._identify_scheduler.rejected(now)
        await self._flush_gap_unless_arbitrating(rejection)

    async def _flush_gap_unless_arbitrating(self, rejection: Rejection | None) -> None:
        match rejection:
            case NextAttempt(attempts=attempts):
                if attempts >= _ARBITRATION_MAX_ATTEMPTS:
                    await self._gap_hold.flush()
            case GaveUp():
                await self._gap_hold.flush()
            case None:
                pass
        self._settle_journal_after_giving_up(rejection)

    def _settle_journal_after_giving_up(self, rejection: Rejection | None) -> None:
        """A track given up on keeps the journal held for one more answer: with
        nothing tracked, the next gap asks the identifier to arbitrate, and an
        answer there still names the record. One failing too settles the side
        as unidentified, rather than holding its entries off the disk until
        the playback ends."""
        playback = self._playback
        if rejection is None or playback is None:
            return
        if playback.given_up:
            playback.given_up = False
            journal.unidentified()
        elif isinstance(rejection, GaveUp):
            playback.given_up = True

    async def _apply_new_releases(self, now: float) -> None:
        answer = self._held_identification.take()
        if answer is not None:
            await self._seed_from(answer, now)

    async def _seed_from(self, answer: Identified, now: float) -> bool:
        seeded = await self._accept_identification(answer)
        if seeded is None:
            return False
        self._identify_scheduler.stop_asking()
        if self._playback is not None:
            self._playback.given_up = False
        await self._settle_seed(now, seeded)
        return True

    async def _accept_identification(self, answer: Identified) -> Seeded | None:
        acceptance = accept(
            answer,
            identify_config=self._identify_config,
            now_playing=self._playhead.now_playing,
        )
        match acceptance:
            case Accepted() as accepted:
                return self._accept(accepted, answer.measured_at())
            case NotInCollection():
                self._held_identification.hold(
                    answer, preferred_track_ref=self._preferred_track_ref()
                )
                return None
            case Rejected():
                return None

    def _accept(self, accepted: Accepted, now: float) -> Seeded:
        readings, identification = accepted.readings, accepted.identification
        likeliest_reading = readings.likeliest
        self._session_generation.bump()
        self._held_identification.cancel()
        for reading in readings.all:
            journal.write_once(
                reading.release.discogs_id,
                entries.CollectionRelease(**as_entry(reading.release)),
            )
        seeded = self._playhead.seed(
            readings,
            identification,
            now=now,
            silence_window=self._quiet_before_seed(
                likeliest_reading.release.ref(likeliest_reading.track)
            ),
        )
        self._name_journal_if_settled()
        journal.write(
            entries.IdentifyAccepted(
                release_id=likeliest_reading.release.discogs_id,
                artist=likeliest_reading.release.artist,
                position=likeliest_reading.track.position,
                title=likeliest_reading.track.title,
                confidence=identification.confidence,
                play_offset_ms=identification.play_offset_ms,
                sample_end_ms=identification.sample_end_ms,
                medley_part=likeliest_reading.medley_part,
                low_confidence=accepted.low_confidence or None,
            )
        )
        return seeded

    def _quiet_before_seed(self, track_ref: TrackRef) -> SilenceWindow | None:
        """A seed confirming the track a local advance moved onto is measured
        against the quiet the advance crossed, which the advance took off the
        boundary."""
        if self._boundary_quiet is not None:
            return self._boundary_quiet
        advanced_onto = self._advanced_onto
        if advanced_onto is not None and advanced_onto.track_ref == track_ref:
            return advanced_onto.quiet
        return None

    def _name_journal_if_settled(self) -> None:
        """The journal is named after the record playing, and while another
        record could equally be playing the name would be a guess that a later
        identification splits the file over."""
        now_playing = self._playhead.now_playing
        if now_playing is None or not self._playhead.settled:
            return
        journal.identified(
            journal.NamedRelease(
                release_id=now_playing.release.discogs_id,
                artist=now_playing.release.artist,
                title=now_playing.release.title,
                side=now_playing.track.side,
                track_index=now_playing.track.index,
            )
        )

    def _preferred_track_ref(self) -> TrackRef | None:
        if self._gap_hold.arbitrating:
            return self._playhead.next_track_ref()
        return self._playhead.track_ref()

    async def _settle_seed(self, now: float, seeded: Seeded) -> None:
        self._seed_span(seeded.previous_track_ref)
        settled_learned = seeded.settled_learned
        if await self._resolve_held_resume(seeded.previous_track_ref):
            return
        if seeded.changed:
            await self._playback_reporter.report_now_playing(
                now, corrects=seeded.previous_track_ref is not None
            )
            return
        if seeded.previous_track_ref is not None:
            self._playhead.mark_verified()
        if settled_learned:
            # The same track, and now the record it is on: what the sinks
            # were told was the likeliest of several.
            await self._playback_reporter.report_now_playing(now, corrects=True)
        elif seeded.duration_learned:
            # Not a correction, but the sinks held a track they could not time.
            await self._playback_reporter.report_now_playing(now)

    def _seed_span(self, previous_track_ref: TrackRef | None) -> None:
        """Reanchors the span of a track the seed confirms, or closes the span
        before at the seeded track's anchor and opens the seeded track's."""
        now_playing = self._playhead.now_playing
        quiet_at = self._take_boundary_quiet()
        self._advanced_onto = None
        music_since = None if self._music is None else self._music.after_lead_in
        if self._playhead.track_ref() == previous_track_ref:
            self._duration_observer.reanchor(now_playing)
            return
        if previous_track_ref is None:
            # Nothing was tracked before, so the quiet ended no track.
            quiet_at = None
        elif now_playing is not None:
            # Closed at the new track's anchor rather than the held gap's onset,
            # which a quiet tail's false gaps drag early.
            self._duration_observer.finish_at(
                at_the_music(now_playing.started_at, music_since),
                self._playhead.track_ref(),
                quiet_at=quiet_at,
            )
        self._duration_observer.start(
            now_playing, quiet_before_at=quiet_at, music_since=music_since
        )

    def _take_boundary_quiet(self) -> float | None:
        """A seed settles every quiet before it: a rest inside the track it
        confirms, or the gap the track it names resumed from."""
        quiet, self._boundary_quiet = self._boundary_quiet, None
        return None if quiet is None else quiet.since

    async def _resolve_held_resume(self, previous_track_ref: TrackRef | None) -> bool:
        """True where the held gap and resume went out. A spurious pair is
        dropped, so the track change goes out as a playing event."""
        gap_began_at = self._gap_hold.began_at
        if not self._gap_hold.arbitrating or gap_began_at is None:
            return False
        if previous_track_ref is not None:
            spurious = self._playhead.track_ref() == previous_track_ref
        else:
            now_playing = self._playhead.now_playing
            spurious = (
                now_playing is not None and now_playing.started_at <= gap_began_at
            )
        if spurious:
            self._gap_hold.drop(held=True)
            return False
        if previous_track_ref is not None:
            self._playhead.mark_verified()
        await self._gap_hold.flush()
        return True

    def _check_overrun(self, now: float) -> None:
        if (
            self._turntable.state is not TurntableState.PLAYING
            or self._identify_scheduler.pending_identify is not None
        ):
            return
        now_playing = self._playhead.now_playing
        if now_playing is None or now_playing.duration_ms is None:
            return
        track_ref = self._playhead.track_ref()
        if self._overrun_checked_track_ref == track_ref:
            return
        overrun_ms = self._identify_config.max_overrun_s * 1000
        if self._playhead.offset_ms(now=now) > now_playing.duration_ms + overrun_ms:
            journal.write(
                entries.PlayheadOverrun(
                    position=now_playing.track.position,
                    title=now_playing.track.title,
                    offset_ms=self._playhead.offset_ms(now=now),
                    duration_ms=now_playing.duration_ms,
                    overrun_s=self._identify_config.max_overrun_s,
                )
            )
            self._overrun_checked_track_ref = track_ref
            # The clip begins where the track should have ended, so it holds
            # the track that followed and none of the fade before it.
            self._identify_scheduler.schedule(
                now,
                ScheduleReason.OVERRUN,
                delay=0,
                clip_from=now_playing.started_at + now_playing.duration_ms / 1000,
            )

    async def _poll_run_out(self, now: float) -> None:
        run_out_transition = self._run_out_hold.take_confirmed(now)
        if run_out_transition is None:
            return
        await self._confirm_run_out(run_out_transition)
        self._identify_scheduler.abandon(ScheduleReason.RUN_OUT)

    async def _confirm_run_out(self, run_out_transition: StampedTransition) -> None:
        # The gap ended the side whatever the playhead said when the quiet
        # began: a duration running long leaves the playhead short of the end.
        await self._gap_hold.flush(side_ended=True)
        await self._playback_reporter.emit(run_out_transition)
        self._duration_observer.discard()

    async def __aenter__(self) -> Self:
        journal.write(entries.ProcessRunning(state=self._turntable.state.value))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._identify_scheduler.aclose()
        await self._held_identification.aclose()
        self._turntable.flush()


@dataclass(frozen=True)
class _AdvancedOnto:
    """The track a local advance moved onto, and the quiet it crossed."""

    track_ref: TrackRef
    quiet: SilenceWindow


@dataclass(frozen=True)
class _Music:
    """The music now playing, and whether a lead-in came before it: a gap, or
    the groove a needle dropped on. A drop into a playing track has none."""

    since: float
    led_in: bool

    @property
    def after_lead_in(self) -> float | None:
        return self.since if self.led_in else None


@dataclass
class _JournaledPlayback:
    """One playback as the journal knows it. A new one at each needle drop,
    so nothing of the playback before carries over."""

    needle_down_at: float
    submissions_at_drop: int
    given_up: bool = False
    """The identifier was given up on and the hold awaits one more answer."""


_MIN_LEAD_IN_S = 1.0
"""Music within this of the needle landing was already playing, and its fingerprint
anchor is the track's own start however far before the music it falls."""

_ARBITRATION_MAX_ATTEMPTS = 3
"""Fewer than max_attempts: a held gap goes out uncorrected rather than minutes late,
and a later match corrects it."""


def _redropped(transition: TurntableTransition) -> bool:
    """A re-drop from stopped skips idle, and is a playback boundary all the
    same: what goes on next may be another record."""
    return (
        transition.from_state is TurntableState.STOPPED
        and transition.to_state is TurntableState.NEEDLE_DOWN
    )
