"""Layer 3: what is on the turntable.

Reads the playback states layer 2 produces as a record being played: which
track, where the needle is in it, and which of those changes are worth
reporting. What is here is the deciding — a gap held until a resume proves it
real, a run-out held until it survives its window, whether the playhead has
overrun its track — composed over the pieces that hold what a decision needs:
whether an answer stands (``acceptance``), the track being timed
(``spans``), the identification waiting on a collection (``rematch``), and
what the sinks have been told (``announce``). Drives layer 2, handing it the
side geometry it cannot determine itself.

Everything offloaded follows the same four rules, because the session moves
while the work runs: the coroutine closes over copies, anything compared
against the previous state is read fresh at apply, anything anchored in time
uses the moment the clip was captured, and the generation is re-checked before a
result is allowed to land.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import TracebackType
from typing import Self

from .. import journal
from ..collection.collection import Readings
from ..collection.release import TrackRef, as_entry
from ..config import Config
from ..generation import SessionGeneration
from ..identify.identification import Identification
from ..journal import entries
from .acceptance import Accepted, NotInCollection, Rejected, verdict_for
from .playhead import GapProven, Playhead, QuietWindow, Resume
from .rematch import HeldIdentification
from .report import Observation, PlaybackReporter
from .scheduler import (
    GaveUp,
    IdentifyAnswer,
    IdentifyScheduler,
    PendingIdentify,
    Retrying,
    Waiting,
)
from .spans import DurationObserver
from .turntable import (
    SideExpectation,
    StateMachine,
    TurntableState,
    TurntableTransition,
)

# A run_out_groove must survive this long before it is announced: a last
# track's quiet fade can blip into run-out and right back (real blips revert
# within ~6 s), while a genuine run-out persists until the needle lifts
# (16 s+ across recorded sessions).
_RUN_OUT_CONFIRM_S = 12.0

# Identify attempts a held gap waits through for its arbitration before going
# out anyway. Identification keeps trying past this, but the events cannot be
# withheld for every remaining attempt: a webhook minutes late is worse than
# one a later match corrects.
_ARBITRATION_MAX_ATTEMPTS = 3


@dataclass
class _HeldGap:
    """A gap held back until it proves real.

    Quiet passages can misread as gaps, and if the same track resumes, neither
    the gap nor the resume goes to the sinks.
    """

    observed: Observation
    # The resume held with the gap when local tracking can't judge it, for
    # the identification to arbitrate.
    resume: Observation | None = None
    # An identification the hold paused, until the gap proves real (drop it)
    # or spurious (resume it).
    interrupted: PendingIdentify | None = None

    def take_interrupted(self) -> PendingIdentify | None:
        """Take the paused identification off the hold, if it paused one."""
        interrupted, self.interrupted = self.interrupted, None
        return interrupted


@dataclass(frozen=True)
class _PlayheadBefore:
    """Where the playhead stood in the instant before a seed landed.

    An identification that lands on the track the playhead already held can
    still change what the sinks can do with it, so the track alone doesn't say
    whether the seed is worth reporting.
    """

    context: TrackRef | None
    duration_known: bool

    @classmethod
    def read(cls, playhead: Playhead) -> Self:
        return cls(context=playhead.context(), duration_known=playhead.duration_known())


class Album:
    def __init__(
        self,
        config: Config,
        machine: StateMachine,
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
        self._pending_gap: _HeldGap | None = None
        # A run-out held until it survives its confirmation window. A
        # reversion to playing within it was a quiet fade, not the run-out.
        self._pending_run_out: Observation | None = None
        # The quiet music is currently in, and the last one it came back
        # from. A seed is measured against the second, because a fingerprint
        # offset measured against another edit puts a track's start before the
        # music was audible, and nothing else would record that it had.
        self._quiet_since: float | None = None
        self._last_quiet: QuietWindow | None = None
        # Context already overrun-checked, so one overrun triggers one
        # re-identify per track (a long outro must not retrigger forever).
        self._overrun_checked: TrackRef | None = None
        # Bumped whenever the session's conclusion about what is playing is
        # replaced, so anything offloaded under the old one can tell.
        self._generation = generation

    @property
    def turntable_state(self) -> TurntableState:
        """What the turntable is doing, as layer 2 concluded it."""
        return self._machine.state

    # -- identification -------------------------------------------------------

    async def _accept_identification(self, answer: IdentifyAnswer) -> bool:
        """Weigh the answer and seed the playhead. Returns success.

        Runs on the loop, so everything it consults (the playhead, the held
        gap, the journal's own file) is the session's current state, not its
        state when the clip went out.
        """
        verdict = verdict_for(
            answer,
            config=self._config.identify,
            playhead=self._playhead.now_playing,
        )
        match verdict:
            case Accepted(readings=readings, ident=ident):
                # Anchored to where in the clip the offset was measured, never
                # to when the answer came back: seeding from the return would
                # push the track's start later by the whole round trip and drag
                # the playhead, the end-of-side signal and every observed
                # duration along with it.
                self._accept(readings, ident, answer.measured_at(ident))
                return True
            case NotInCollection(candidates=candidates):
                # A record bought since startup looks like this. Ask for the
                # collection's new additions and keep the identification: if
                # the record turns up, it can be matched without spending
                # another identify call, while this side is still playing.
                self._held_identification.hold(candidates, self._preferred_context())
                return False
            case Rejected():
                return False

    def _accept(self, readings: Readings, ident: Identification, now: float) -> None:
        """Take the answer, and every record on the shelf it could still be.

        The likeliest is what names the journal and what the sinks are told.
        Every candidate's tracklist is journaled, though, because the playhead
        is reasoning with all of them until one is left.
        """
        match = readings.likeliest
        # A new conclusion about what is playing. Anything still out on the
        # network was asked about the old one.
        self._generation.bump()
        # Something matched, so an earlier unmatched identification is stale.
        # Re-seeding from it once the collection grows would undo this.
        self._held_identification.cancel()
        journal.identified(
            journal.NamedRecord(
                release_id=match.release.discogs_id,
                artist=match.release.artist,
                title=match.release.title,
                side=match.track.side,
                track_index=match.track.index,
            )
        )
        # Once per release per journal: the tracklist in force is what the
        # whole timing model rests on, and it is all a replay needs.
        for candidate in readings.all:
            journal.write_once(
                candidate.release.discogs_id,
                entries.CollectionRelease(**as_entry(candidate.release)),
            )
        self._playhead.seed(readings, ident, now=now, quiet=self._last_quiet)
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

    async def _settle_seed(self, now: float, before: _PlayheadBefore) -> None:
        """Settle spans and events for a seed that just landed."""
        self._note_seed(before.context)
        if await self._resolve_held_resume(now, before.context):
            return
        # Send a playing update when identification changed what's known:
        # first context after a bare playing event, or a corrected track.
        if self._playhead.context() != before.context:
            # A later answer replacing an earlier conclusion is a correction, not
            # the fulfilment of the TrackStarted that opened this track.
            await self._reporter.report_now_playing(
                now, corrects=before.context is not None
            )
            return
        if before.context is not None:
            # A verify that confirms the current track is not a change, and
            # further ambiguity on that track won't ask again.
            self._playhead.mark_verified(before.context)
        if not before.duration_known and self._playhead.duration_known():
            # The identification supplied a duration the tracklist left blank.
            # The sinks hold the right track and cannot time it: a display's
            # progress bar has nothing to advance for as long as the track
            # lasts. Not a correction, since the track is the one they were
            # told about.
            await self._reporter.report_now_playing(now)

    # -- unrecognized records -------------------------------------------------

    async def _apply_new_releases(self, now: float) -> None:
        """Seed from an identification the grown collection did recognize."""
        found = self._held_identification.take()
        if found is None:
            return
        ident, readings = found
        # Read here rather than when the second look went out: the state in
        # the instant before the seed lands is the only one it can be said to
        # have changed.
        before = _PlayheadBefore.read(self._playhead)
        self._accept(readings, ident, now)
        self._identify.stop_asking()
        await self._settle_seed(now, before)

    # -- observed durations ---------------------------------------------------

    def _note_seed(self, context_before: TrackRef | None) -> None:
        """Update duration spans for what an identification just seeded."""
        now_playing = self._playhead.now_playing
        if self._playhead.context() == context_before:
            self._durations.reanchor(now_playing)
            return
        if context_before is not None and now_playing is not None:
            # The previous track ended where the identification put the new
            # track's start.
            # Boundary-to-boundary matches how published durations are cut,
            # and unlike the held gap's onset it can't be dragged early by
            # a quiet tail's false gaps folding into the real one.
            self._durations.finish_at(now_playing.started_at, self._playhead.context())
        self._durations.start(now_playing)

    async def _apply_identify(self, now: float) -> None:
        """Act on an identification that has come back."""
        answer = self._identify.take()
        if answer is None:
            return
        # Read here rather than at submit: this is the session's state in the
        # instant before the seed lands, the only reading against which the
        # identification can be said to have changed anything.
        before = _PlayheadBefore.read(self._playhead)
        if await self._accept_identification(answer):
            self._identify.stop_asking()
            await self._settle_seed(now, before)
            return
        # A held gap cannot be proven spurious once nothing is coming to
        # prove it with, and emitting a real gap late beats dropping it.
        match self._identify.rejected(now):
            case Retrying(attempts=attempts):
                # Still arbitrating, but not for every remaining attempt.
                if attempts >= _ARBITRATION_MAX_ATTEMPTS:
                    await self._flush_pending_gap(now)
            case GaveUp():
                # Nothing more is coming about this track at all.
                journal.unidentified()
                await self._flush_pending_gap(now)
            case Waiting():
                # None for a long while; the events cannot wait it out.
                await self._flush_pending_gap(now)
            case None:
                pass

    def _check_overrun(self, now: float) -> None:
        """Catch segues the level signal doesn't show.

        When the playhead runs well past the current track's expected end
        with no gap detected, the next track has probably segued in
        unnoticed: re-identify once (per track) to resync.
        """
        if (
            self._machine.state is not TurntableState.PLAYING
            or self._identify.pending is not None
        ):
            return
        now_playing = self._playhead.now_playing
        if now_playing is None or now_playing.track.duration_ms is None:
            return
        key = self._playhead.context()
        if self._overrun_checked == key:
            return
        overrun_ms = self._config.identify.max_overrun_s * 1000
        if (
            self._playhead.playhead_ms(now=now)
            > now_playing.track.duration_ms + overrun_ms
        ):
            journal.write(
                entries.PlayheadOverrun(
                    position=now_playing.track.position,
                    title=now_playing.track.title,
                    playhead_ms=self._playhead.playhead_ms(now=now),
                    duration_ms=now_playing.track.duration_ms,
                    overrun_s=self._config.identify.max_overrun_s,
                )
            )
            self._overrun_checked = key
            # The ring already holds current music, so identify immediately.
            self._identify.schedule(now, "overrun", delay=0)

    # -- per-transition handling ----------------------------------------------

    async def _handle(self, transition: TurntableTransition, now: float) -> None:
        target = transition.next

        if transition.prev is TurntableState.IDLE:
            # A needle went down on something. Hold the journal until an
            # identification determines whether it is the next side of the
            # record the open file already holds, or a different record.
            journal.playback_began(now)

        if target is TurntableState.PLAYING:
            # Music is back. Any identification still carrying a due time from
            # before the quiet stretch would sample straight through it.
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

        # Any other transition means a held gap was real, so emit it first.
        await self._flush_pending_gap(now)
        if target is TurntableState.PLAYING:
            # Fresh needle drop / side flip: identify once music is captured.
            self._identify.schedule(now, "needle_down")
        else:
            # Playback context is gone, so abandon any pending identification.
            # The current span too: run-out and stop anchors under-measure
            # deep fades, and a wrong trusted duration is worse than none.
            self._identify.abandon("playback_ended")
            self._durations.discard()

        # Stamped before the playhead is forgotten below, since what was
        # playing is the only thing that knows the side and the record are
        # over.
        observed = self._reporter.observe(transition, now)

        if target is TurntableState.IDLE:
            self._forget_current_record()
            # Only needle_down returns to idle without music: the onset was a
            # false alarm, and nothing came off the shelf.
            journal.playback_ended(
                played=transition.prev is not TurntableState.NEEDLE_DOWN
            )

        await self._reporter.emit(observed, now)

    def _forget_current_record(self) -> None:
        """Forget the record that was on. The same one played again gets fresh
        overrun/verify checks along with a fresh playhead."""
        journal.write(entries.PlayheadReset())
        self._playhead.reset()
        self._generation.bump()
        self._overrun_checked = None
        # Both describe the playback that just ended. A quiet stretch kept
        # past it would be measured against the next side's first anchor,
        # which is minutes of idle away from it.
        self._quiet_since = None
        self._last_quiet = None

    # -- held gaps -------------------------------------------------------------

    def _hold_gap(self, transition: TurntableTransition, now: float) -> None:
        """Withhold a gap until a resume settles whether it was real."""
        if self._pending_gap is not None:
            # Quiet again while a held gap is being arbitrated: the brief
            # music burst wasn't worth reporting, so the new quiet
            # continues the original held gap. The arbitrating
            # identification keeps its schedule, or a very quiet next
            # track (each flap re-deferring it) could starve it forever.
            self._pending_gap.resume = None
            journal.write(entries.GapContinued())
            return
        # An in-flight identification pauses with the gap, since a real gap
        # makes the clip stale and a spurious one resumes it against fresh
        # audio. An identification already on the network sent pre-gap
        # audio and cannot be paused with the rest. Drop it, and count the
        # attempt, because the call went out. A spurious gap resumes the
        # schedule against fresh audio, on whatever attempts remain.
        self._quiet_since = now
        self._pending_gap = _HeldGap(
            observed=self._reporter.observe(transition, now),
            interrupted=self._identify.interrupt("gap"),
        )
        journal.write(entries.GapHeld())

    async def _resume_from_gap(
        self, transition: TurntableTransition, now: float
    ) -> None:
        """Music again after quiet: suppress the held gap, hold it for
        arbitration, or let it and the resume out."""
        gap = self._pending_gap
        interrupted = None if gap is None else gap.take_interrupted()
        self._close_quiet_window(now)
        resume = self._advance_playhead(now)
        if gap is not None:
            if resume.gap is GapProven.UNDECIDED:
                self._hold_for_arbitration(gap, transition, resume, now)
                return
            if resume.gap is GapProven.SPURIOUS:
                self._suppress_spurious_gap(resume, interrupted, now)
                return
        if resume.advanced:
            self._advance_span(gap, now)
        await self._flush_pending_gap(now)
        if resume.gap is GapProven.REAL and resume.ask is not None:
            # Only a resume the playhead called real asks here. With no gap
            # held there is nothing to suppress or arbitrate, and whatever
            # flushed the gap already left identification running.
            self._identify.schedule(now, resume.ask)
        await self._reporter.report(transition, now)

    def _close_quiet_window(self, now: float) -> None:
        """Record the quiet the music has just come back from.

        Kept past the gap's own flush: an arbitration seeds the playhead long
        after the events went out, and the anchor it seeds is still the one
        being measured against this quiet. The quiet ends where the music
        began rather than at this transition, which the debounce puts seconds
        later.
        """
        if self._quiet_since is None:
            return
        onset = self._machine.music_since
        self._last_quiet = QuietWindow(
            since=self._quiet_since, until=now if onset is None else onset
        )
        self._quiet_since = None

    def _advance_span(self, gap: _HeldGap | None, now: float) -> None:
        """Close the track's measurement where its music stopped, and open
        the next one's where the resume anchored it.

        So the quiet between them is in neither span, which is how a published
        duration is cut. Closing at the resume instead put the whole gap
        inside the track, and every observed duration ran seconds long.
        """
        self._durations.finish_at(
            now if gap is None else gap.observed.now, self._playhead.context()
        )
        self._durations.start(self._playhead.now_playing)

    def _advance_playhead(self, now: float) -> Resume:
        """Move the playhead across the gap and report what the move was."""
        before = self._playhead.now_playing
        playhead_ms = self._playhead.playhead_ms(now=now)
        resume = self._playhead.advance_on_resume(now=now)
        journal.write(
            entries.PlayheadResume(
                gap=resume.gap.name.lower(),
                advanced=resume.advanced,
                ask=resume.ask,
                playhead_ms=playhead_ms,
                duration_ms=before.track.duration_ms if before else None,
            )
        )
        return resume

    def _hold_for_arbitration(
        self,
        gap: _HeldGap,
        transition: TurntableTransition,
        resume: Resume,
        now: float,
    ) -> None:
        """Keep holding both events until an identification judges the resume.

        No context at all, or a boundary-looking resume against a seeded
        duration that may belong to a different edit.
        """
        gap.resume = self._reporter.observe(transition, now)
        journal.write(entries.GapArbitrating())
        # An arbitration already scheduled before a quiet flap keeps its due
        # time.
        if resume.ask is not None and self._identify.pending is None:
            self._identify.schedule(now, resume.ask)

    def _suppress_spurious_gap(
        self, resume: Resume, interrupted: PendingIdentify | None, now: float
    ) -> None:
        """Drop the held gap: the same track is (probably) still playing.

        Externally nothing happened, so neither the gap nor the resume is
        emitted. Where it is only probable the playhead asks for an
        identification, and a confirmed track change then goes out as an
        ordinary playing update.
        """
        self._pending_gap = None
        if resume.ask is not None:
            self._identify.schedule(now, resume.ask)
        elif interrupted is not None:
            # The spurious gap paused an identification: resume it against
            # post-gap audio, on whatever attempts remain.
            self._identify.resume(now, interrupted)
        journal.write(entries.GapSuppressed())

    async def _flush_pending_gap(
        self, now: float, *, side_ended: bool | None = None
    ) -> None:
        """Report a held gap. ``side_ended`` overrides what the hold stamped,
        for a caller that has since learned the quiet ended the side."""
        gap = self._pending_gap
        if gap is None:
            return
        self._pending_gap = None
        journal.write(entries.GapFlushed(with_resume=gap.resume is not None))
        observed = gap.observed
        if side_ended is not None:
            observed = replace(observed, side_ended=side_ended)
        await self._reporter.emit(observed, now)
        if gap.resume is not None:
            await self._reporter.emit(gap.resume, now)

    async def _resolve_held_resume(
        self, now: float, context_before: TrackRef | None
    ) -> bool:
        """Arbitrate a held gap+resume once an identification has seeded.

        With prior context (a boundary-looking resume against a seeded
        duration), the fingerprint settles it: a different track means the gap
        was real. With none, the play offset settles it: a track that was
        already playing when the gap began makes it an intra-track quiet
        passage. A real gap emits both held events, the resume with the fresh
        context. A spurious one drops both, leaving the context change to go
        out as an ordinary playing update. Returns True when the held events
        went out.
        """
        gap = self._pending_gap
        if gap is None or gap.resume is None:
            return False
        if context_before is not None:
            spurious = self._playhead.context() == context_before
        else:
            now_playing = self._playhead.now_playing
            spurious = (
                now_playing is not None and now_playing.started_at <= gap.observed.now
            )
        if spurious:
            self._pending_gap = None
            journal.write(entries.GapSuppressed(held=True))
            return False
        if context_before is not None:
            # The fingerprint just confirmed the new track: further
            # ambiguous resumes on it are same-track without asking again.
            self._playhead.mark_verified(self._playhead.context())
        await self._flush_pending_gap(now)
        return True

    # -- held run-outs ---------------------------------------------------------

    def _hold_run_out(self, transition: TurntableTransition, now: float) -> None:
        """Withhold a run-out until it survives its confirmation window: a
        last track's quiet fade can blip into run-out and right back."""
        self._pending_run_out = self._reporter.observe(transition, now)
        journal.write(entries.RunOutHeld())

    async def _settle_held_run_out(self, target: TurntableState, now: float) -> bool:
        """Judge a held run-out by where the needle went next.

        Returns whether the move was the reversion that suppressed it, which
        is the one that leaves nothing else for the transition to mean.
        """
        if self._pending_run_out is None:
            return False
        if target is TurntableState.PLAYING:
            # Reverted within the window: a quiet fade still playing.
            # Externally nothing happened, so the context stands and the
            # in-flight identification (if any) keeps polling.
            self._pending_run_out = None
            journal.write(entries.RunOutSuppressed())
            return True
        # Leaving run-out any other way confirms it was real.
        await self._flush_pending_run_out(now)
        return False

    async def _poll_run_out(self, now: float) -> None:
        """Announce a held run-out once it has survived its window."""
        run_out = self._pending_run_out
        if run_out is None or now - run_out.now < _RUN_OUT_CONFIRM_S:
            return
        await self._flush_pending_run_out(now)
        # Playback context is over, so abandon any pending identification.
        self._identify.abandon("run_out")

    async def _flush_pending_run_out(self, now: float) -> None:
        run_out = self._pending_run_out
        if run_out is None:
            return
        self._pending_run_out = None
        journal.write(entries.RunOutConfirmed())
        # The gap that led into the run-out was real, so it goes first. It
        # ended the side, whatever the playhead said when the quiet began:
        # the run-out is reached by playing off the last track, and a
        # duration running long leaves the playhead short of the end. The
        # gap's own ending is the one the sinks receive, since it closes the
        # track and the run-out's is dropped behind it.
        await self._flush_pending_gap(now, side_ended=True)
        await self._reporter.emit(run_out, now)
        # The side is over, and its last track gets no observed duration:
        # run-out anchors under-measure deep fades.
        self._durations.discard()

    # -- tracked context -------------------------------------------------------

    def _preferred_context(self) -> TrackRef | None:
        """Where local tracking expects the identification to land.

        While a boundary-looking resume is being arbitrated the likeliest
        answer is the next track, not the one whose expected end the
        playhead just crossed.
        """
        gap = self._pending_gap
        if gap is not None and gap.resume is not None:
            return self._playhead.next_context()
        return self._playhead.context()

    # -- driving ---------------------------------------------------------------

    async def step(self, now: float) -> None:
        """Advance one block: read the turntable, act, poll what is time-driven."""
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
        # Ask a grown collection about an identification it didn't recognize.
        await self._held_identification.poll(playing=playing)
        self._check_overrun(now)
        await self._poll_run_out(now)
        journal.poll(now)

    async def __aenter__(self) -> Self:
        """Open the source and the sinks, ready for the first :meth:`step`."""
        self._machine.start()
        await self._reporter.__aenter__()
        journal.write(entries.SessionRunning(state=self._machine.state.value))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close what the entry opened, flushing the level trace."""
        await self._identify.aclose()
        await self._held_identification.aclose()
        self._machine.flush()
        self._machine.stop()
        await self._reporter.__aexit__(exc_type, exc_value, traceback)
