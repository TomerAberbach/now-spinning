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
uses the moment the clip was captured, and the epoch is re-checked before a
result is allowed to land.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import TracebackType
from typing import Self

from .. import journal
from ..catalog.collection import Collection, Match
from ..catalog.release import TrackRef, as_entry
from ..config import Config
from ..epoch import Epoch
from ..identify.identification import Identification
from ..identify.scheduler import (
    Answer,
    GaveUp,
    IdentifyScheduler,
    Pending,
    Resolve,
    Retrying,
    Waiting,
)
from ..journal import records
from ..thread import to_thread
from .acceptance import Accepted, NotInCollection, Rejected, verdict_for
from .rematch import HeldIdentification
from .reporting import PlaybackReporter
from .spans import DurationObserver
from .tracker import Resume, Tracker
from .turntable import SideExpectation, State, StateMachine, Transition

# A run_out_groove must survive this long before it is announced: a last
# track's quiet fade can blip into run-out and right back (real blips revert
# within ~6 s), while a genuine run-out persists until the needle lifts
# (16 s+ across recorded sessions).
_RUN_OUT_CONFIRM_S = 12.0

# Identify attempts a held gap waits through for its arbitration before going
# out anyway. Identification keeps trying past this, but the events cannot be
# withheld for the whole budget: a webhook minutes late is worse than one a
# later match corrects.
_ARBITRATION_MAX_ATTEMPTS = 3


def collection_resolver(
    collection: Collection, config: Config
) -> Resolve[TrackRef, Match]:
    """How the identify task turns a fingerprint into a release and a track.

    Runs inside that task rather than on the loop, because the fuzzy match is
    slow enough to cost a session an inter-track gap. So an ambiguous
    fingerprint (a title-variant tie) defers to where local tracking put the
    needle when the clip was taken, not to where the playhead has since got
    to. The threshold is read per call, not bound here, so a configuration
    changed after the wiring still takes effect.

    This is where identification meets the collection, and the only place the
    two are composed: the schedule below knows nothing about a collection, and
    the collection knows nothing about being asked from a thread.
    """

    async def resolve(ident: Identification, prefer: TrackRef | None) -> Match | None:
        return await to_thread(
            collection.match,
            ident,
            config.discogs.match_threshold,
            prefer=prefer,
        )

    return resolve


@dataclass
class _HeldGap:
    """A gap held back until it proves real.

    Quiet passages can misread as gaps, and if the same track resumes, neither
    the gap nor the resume goes to the sinks.
    """

    transition: Transition
    since: float  # monotonic gap onset
    # The resume held with the gap when local tracking can't judge it. The
    # identification arbitrates.
    resume: Transition | None = None
    # An identification the hold paused, until the gap proves real (drop it)
    # or spurious (resume it).
    interrupted: Pending | None = None


@dataclass
class _HeldRunOut:
    """A run-out held until it survives its confirmation window. A reversion
    to playing within it was a quiet fade, not the run-out."""

    transition: Transition
    since: float


class Album:
    def __init__(
        self,
        config: Config,
        machine: StateMachine,
        tracker: Tracker,
        identify: IdentifyScheduler[TrackRef, Match],
        held_identification: HeldIdentification,
        durations: DurationObserver,
        reporter: PlaybackReporter,
        epoch: Epoch,
    ):
        self._config = config
        self._machine = machine
        self._tracker = tracker
        self._identify = identify
        self._held_identification = held_identification
        self._durations = durations
        self._reporter = reporter
        self._pending_gap: _HeldGap | None = None
        self._pending_run_out: _HeldRunOut | None = None
        # Context already overrun-checked, so one overrun triggers one
        # re-identify per track (a long outro must not retrigger forever).
        self._overrun_checked: TrackRef | None = None
        # Context a verify already confirmed: further ambiguous resumes for
        # the same track are same-track without identifying again (a long
        # quiet tail must not spend a verify call per false gap).
        self._verified_same: TrackRef | None = None
        # Bumped whenever the session's conclusion about what is playing is
        # replaced, so anything offloaded under the old one can tell.
        self._epoch = epoch

    @property
    def turntable_state(self) -> State:
        """What the turntable is doing, as layer 2 concluded it."""
        return self._machine.state

    # -- identification -------------------------------------------------------

    async def _accept_identification(self, answer: Answer[Match]) -> bool:
        """Weigh the answer and seed the tracker. Returns success.

        Runs on the loop, so everything it consults (the playhead, the held
        gap, the journal's own file) is the session's current state, not its
        state when the clip went out.
        """
        verdict = verdict_for(
            answer,
            config=self._config.identify,
            playhead=self._tracker.now_playing,
        )
        match verdict:
            case Accepted(match=matched, ident=ident):
                # Anchored to when the clip was taken, never to when the answer
                # came back: the play offset is measured against the clip, so
                # seeding from the return would push the track's start later by
                # the whole round trip and drag the playhead, the end-of-side
                # signal and every observed duration along with it.
                self._accept(matched, ident, answer.captured_at)
                return True
            case NotInCollection(ident=ident):
                # A record bought since startup looks like this. Ask for the
                # collection's new additions and keep the identification: if
                # the record turns up, it can be matched without spending
                # another identify call, while this side is still playing.
                self._held_identification.hold(ident)
                return False
            case Rejected():
                return False

    def _accept(self, match: Match, ident: Identification, now: float) -> None:
        # A new conclusion about what is playing. Anything still out on the
        # network was asked about the old one.
        self._epoch.bump()
        # Something matched, so an earlier unmatched identification is stale.
        # Re-seeding from it once the collection grows would undo this.
        self._held_identification.cancel()
        journal.identified(
            journal.NamedRecord(
                release_id=match.release.discogs_id,
                artist=match.release.artist,
                title=match.release.title,
                side=match.track.side,
            )
        )
        # Once per release per journal: the tracklist in force is what the
        # whole timing model rests on, and it is all a replay needs.
        journal.write_once(
            match.release.discogs_id,
            records.CollectionRelease(**as_entry(match.release)),
        )
        self._tracker.seed(match, ident, now=now)
        journal.write(
            records.IdentifyAccepted(
                release_id=match.release.discogs_id,
                artist=match.release.artist,
                position=match.track.position,
                title=match.track.title,
                score=ident.score,
                play_offset_ms=ident.play_offset_ms,
            )
        )

    async def _settle_seed(self, now: float, context_before: TrackRef | None) -> None:
        """Settle spans and events for a seed that just landed."""
        self._note_seed(context_before)
        if await self._resolve_held_resume(now, context_before):
            return
        # Send a playing update when identification changed what's known:
        # first context after a bare playing event, or a corrected track.
        # A verify that confirms the current track needs no update, and
        # further ambiguity on that track won't ask again.
        if self._tracker.context() != context_before:
            # A later answer replacing an earlier conclusion is a correction, not
            # the fulfilment of the TrackStarted that opened this track.
            await self._reporter.report_now_playing(
                now, corrects=context_before is not None
            )
        elif context_before is not None:
            self._verified_same = context_before

    # -- unrecognized records -------------------------------------------------

    async def _poll_new_releases(self) -> None:
        """Ask a grown collection about an identification it didn't recognize."""
        await self._held_identification.poll(
            playing=self._machine.state is State.PLAYING,
            prefer=self._preferred_context(),
        )

    async def _apply_new_releases(self, now: float) -> None:
        """Seed from an identification the grown collection did recognize."""
        found = self._held_identification.take()
        if found is None:
            return
        ident, match = found
        # Read here rather than when the second look went out: the state in
        # the instant before the seed lands is the only one it can be said to
        # have changed.
        context_before = self._tracker.context()
        self._accept(match, ident, now)
        self._identify.stop_asking()
        await self._settle_seed(now, context_before)

    # -- observed durations ---------------------------------------------------

    def _note_seed(self, context_before: TrackRef | None) -> None:
        """Update duration spans for what an identification just seeded."""
        now_playing = self._tracker.now_playing
        if self._tracker.context() == context_before:
            self._durations.reanchor(now_playing)
            return
        if context_before is not None and now_playing is not None:
            # The previous track ended where the identification put the new
            # track's start.
            # Boundary-to-boundary matches how published durations are cut,
            # and unlike the held gap's onset it can't be dragged early by
            # a quiet tail's false gaps folding into the real one.
            self._durations.finish_at(now_playing.started_at)
        self._durations.start(now_playing)

    async def _poll_identify(self, now: float) -> None:
        await self._identify.poll(
            now,
            playing=self._machine.state is State.PLAYING,
            prefer=self._preferred_context(),
        )

    async def _apply_identify(self, now: float) -> None:
        """Act on an identification that has come back."""
        answer = self._identify.take()
        if answer is None:
            return
        # Read here rather than at submit: this is the session's state in the
        # instant before the seed lands, the only reading against which the
        # identification can be said to have changed anything.
        context_before = self._tracker.context()
        if await self._accept_identification(answer):
            self._identify.stop_asking()
            await self._settle_seed(now, context_before)
            return
        # A held gap cannot be proven spurious once nothing is coming to
        # prove it with, and emitting a real gap late beats dropping it.
        match self._identify.rejected(now):
            case Retrying(attempts=attempts):
                # Still arbitrating, but not for the whole budget.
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
        """Catch gapless track transitions the level signal doesn't show.

        When the playhead runs well past the current track's expected end
        with no gap detected, the next track has probably segued in
        unnoticed: re-identify once (per track) to resync.
        """
        if (
            self._machine.state is not State.PLAYING
            or self._identify.pending is not None
        ):
            return
        now_playing = self._tracker.now_playing
        if now_playing is None or now_playing.track.duration_ms is None:
            return
        key = self._tracker.context()
        if self._overrun_checked == key:
            return
        overrun_ms = self._config.identify.overrun_grace_s * 1000
        if (
            self._tracker.playhead_ms(now=now)
            > now_playing.track.duration_ms + overrun_ms
        ):
            journal.write(
                records.TrackerOverrun(
                    position=now_playing.track.position,
                    title=now_playing.track.title,
                    playhead_ms=self._tracker.playhead_ms(now=now),
                    duration_ms=now_playing.track.duration_ms,
                    grace_s=self._config.identify.overrun_grace_s,
                )
            )
            self._overrun_checked = key
            # The ring already holds current music, so identify immediately.
            self._identify.schedule(now, "overrun", delay=0)

    # -- per-transition handling ----------------------------------------------

    async def _handle(self, transition: Transition, now: float) -> None:
        target = transition.next

        if transition.prev is State.IDLE:
            # A needle went down on something. Hold the journal until an
            # identification determines whether it is the next side of the
            # record the open file already holds, or a different record.
            journal.playback_began(now)

        if target is State.PLAYING:
            # Music is back. Any identification still carrying a due time from
            # before the quiet stretch would sample straight through it.
            self._identify.defer(now)

        if target is State.SILENCE and transition.prev is State.PLAYING:
            self._hold_gap(transition, now)
            return

        if target is State.PLAYING and transition.prev is State.SILENCE:
            await self._resume_from_gap(transition, now)
            return

        if target is State.RUN_OUT_GROOVE:
            # Hold the run-out until it survives its confirmation window: a
            # last track's quiet fade can blip into run-out and right back.
            self._pending_run_out = _HeldRunOut(transition=transition, since=now)
            journal.write(records.RunOutHeld())
            return

        if (
            transition.prev is State.RUN_OUT_GROOVE
            and self._pending_run_out is not None
        ):
            if target is State.PLAYING:
                # Reverted within the window: a quiet fade still playing.
                # Externally nothing happened, so the context stands and the
                # in-flight identification (if any) keeps polling.
                self._pending_run_out = None
                journal.write(records.RunOutSuppressed())
                return
            # Leaving run-out any other way confirms it was real.
            await self._flush_pending_run_out(now)

        # Any other transition means a held gap was real, so emit it first.
        await self._flush_pending_gap(now)
        if target is State.PLAYING:
            # Fresh needle drop / side flip: identify once music is captured.
            self._identify.schedule(now, "needle_down")
        else:
            # Playback context is gone, so abandon any pending identification.
            # The current span too: run-out and stop anchors under-measure
            # deep fades, and a wrong trusted duration is worse than none.
            self._identify.abandon("playback_ended")
            self._durations.discard()

        if target is State.IDLE:
            self._forget_current_record()
            # Only needle_down returns to idle without music: the onset was a
            # false alarm, and nothing came off the shelf.
            journal.playback_ended(played=transition.prev is not State.NEEDLE_DOWN)

        await self._reporter.report(transition, now)

    def _forget_current_record(self) -> None:
        """Forget the record that was on. The same one played again gets fresh
        overrun/verify checks along with a fresh tracker."""
        journal.write(records.TrackerReset())
        self._tracker.reset()
        self._epoch.bump()
        self._overrun_checked = None
        self._verified_same = None

    # -- held gaps -------------------------------------------------------------

    def _hold_gap(self, transition: Transition, now: float) -> None:
        """Withhold a gap until a resume settles whether it was real."""
        if self._pending_gap is not None:
            # Quiet again while a held gap is being arbitrated: the brief
            # music burst wasn't worth reporting, so the new quiet
            # continues the original held gap. The arbitrating
            # identification keeps its schedule, or a very quiet next
            # track (each flap re-deferring it) could starve it forever.
            self._pending_gap.resume = None
            journal.write(records.GapContinued())
            return
        # An in-flight identification pauses with the gap, since a real gap
        # makes the clip stale and a spurious one resumes it against fresh
        # audio. An identification already on the network sent pre-gap
        # audio and cannot be paused with the rest. Drop it. A spurious gap
        # resumes the schedule against fresh audio, on what is left of the
        # budget the dropped call has already been charged to.
        self._pending_gap = _HeldGap(
            transition=transition,
            since=now,
            interrupted=self._identify.interrupt("gap"),
        )
        journal.write(records.GapHeld())

    async def _resume_from_gap(self, transition: Transition, now: float) -> None:
        """Music again after quiet: suppress the held gap, hold it for
        arbitration, or let it and the resume out."""
        gap = self._pending_gap
        interrupted = gap.interrupted if gap is not None else None
        if gap is not None:
            gap.interrupted = None
        result = self._advance_playhead(now)
        if gap is not None:
            if self._hold_for_arbitration(gap, transition, result, now):
                return
            if self._suppress_spurious_gap(result, interrupted, now):
                return
        if result is Resume.ADVANCED:
            # The advance anchors the next track at this resume, and the
            # previous track's span ends at the same boundary.
            self._durations.finish_at(now)
            self._durations.start(self._tracker.now_playing)
        await self._flush_pending_gap(now)
        self._schedule_identify_after_resume(result, now)
        await self._reporter.report(transition, now)

    def _advance_playhead(self, now: float) -> Resume:
        """Move the playhead across the gap and report what the move was."""
        before = self._tracker.now_playing
        playhead_ms = self._tracker.playhead_ms(now=now)
        result = self._tracker.advance_on_resume(now=now)
        journal.write(
            records.TrackerResume(
                result=result.name,
                playhead_ms=playhead_ms,
                duration_ms=before.track.duration_ms if before else None,
            )
        )
        return result

    def _hold_for_arbitration(
        self, gap: _HeldGap, transition: Transition, result: Resume, now: float
    ) -> bool:
        """Keep holding both events when local tracking can't judge the resume.

        No context at all, or a boundary-looking resume against a seeded
        duration that may belong to a different edit. The identification
        arbitrates. Returns whether the resume was held.
        """
        undecidable = (
            result is Resume.REIDENTIFY and self._tracker.now_playing is None
        ) or result is Resume.VERIFY_BOUNDARY
        if not undecidable:
            return False
        gap.resume = transition
        journal.write(records.GapArbitrating(resume=result.name))
        # An arbitration already scheduled before a quiet flap keeps its due
        # time.
        if self._identify.pending is None:
            self._identify.schedule(now, "arbitrate")
        return True

    def _suppress_spurious_gap(
        self, result: Resume, interrupted: Pending | None, now: float
    ) -> bool:
        """Drop the held gap when the same track (probably) resumed.

        Externally nothing happened, so neither the gap nor the resume is
        emitted. When it's only probable, an identification arbitrates, and a
        confirmed track change then goes out as a playing update. Returns
        whether the gap was dropped.
        """
        if result not in (Resume.SAME_TRACK, Resume.VERIFY):
            return False
        self._pending_gap = None
        # The verified-same guard assumes durations settle later resumes.
        # With no timing model every resume is VERIFY, so honouring it would
        # silence the rest of the side.
        if result is Resume.VERIFY and (
            not self._tracker.duration_known()
            or self._verified_same != self._tracker.context()
        ):
            self._identify.schedule(now, "verify")
        elif interrupted is not None:
            # The spurious gap paused an identification: resume it against
            # post-gap audio, on what is left of its budget.
            self._identify.resume(now, interrupted)
        journal.write(records.GapSuppressed(resume=result.name))
        return True

    def _schedule_identify_after_resume(self, result: Resume, now: float) -> None:
        """Ask for an identification the resume left the tracker needing."""
        if result is Resume.REIDENTIFY:
            # Divergence or unseeded tracker: re-identify.
            self._identify.schedule(now, "reidentify")
        elif result is Resume.ADVANCED and not self._tracker.duration_known():
            # Advanced into a track with no duration: nothing to track
            # locally with, so spend its one identify now. The seed adopts
            # the identified duration and re-arms the timing model.
            self._identify.schedule(now, "advanced_without_duration")

    async def _flush_pending_gap(self, now: float) -> None:
        gap = self._pending_gap
        if gap is None:
            return
        self._pending_gap = None
        journal.write(records.GapFlushed(with_resume=gap.resume is not None))
        await self._reporter.report(gap.transition, now)
        if gap.resume is not None:
            await self._reporter.report(gap.resume, now)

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
            spurious = self._tracker.context() == context_before
        else:
            now_playing = self._tracker.now_playing
            spurious = now_playing is not None and now_playing.started_at <= gap.since
        if spurious:
            self._pending_gap = None
            journal.write(records.GapSuppressed(resume=None, held=True))
            return False
        if context_before is not None:
            # The fingerprint just confirmed the new track: further
            # ambiguous resumes on it are same-track without asking again.
            self._verified_same = self._tracker.context()
        await self._flush_pending_gap(now)
        return True

    # -- held run-outs ---------------------------------------------------------

    async def _poll_run_out(self, now: float) -> None:
        """Announce a held run-out once it has survived its window."""
        run_out = self._pending_run_out
        if run_out is None or now - run_out.since < _RUN_OUT_CONFIRM_S:
            return
        await self._flush_pending_run_out(now)
        # Playback context is over, so abandon any pending identification.
        self._identify.abandon("run_out")

    async def _flush_pending_run_out(self, now: float) -> None:
        run_out = self._pending_run_out
        if run_out is None:
            return
        self._pending_run_out = None
        journal.write(records.RunOutConfirmed())
        # The gap that led into the run-out was real, so it goes first.
        await self._flush_pending_gap(now)
        await self._reporter.report(run_out.transition, now)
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
            return self._tracker.next_context()
        return self._tracker.context()

    # -- driving ---------------------------------------------------------------

    async def step(self, now: float) -> None:
        """Advance one frame: read the turntable, act, poll what is time-driven."""
        transition = self._machine.step(
            now,
            expect=SideExpectation(
                at_end_of_side=self._tracker.at_end_of_side(now=now),
                near_track_end=self._tracker.near_track_end(now=now),
            ),
        )
        if transition is not None:
            await self._handle(transition, now)
        await self._apply_identify(now)
        await self._poll_identify(now)
        await self._apply_new_releases(now)
        await self._poll_new_releases()
        self._check_overrun(now)
        await self._poll_run_out(now)
        journal.poll(now)

    async def __aenter__(self) -> Self:
        """Open the source and the sinks, ready for the first :meth:`step`."""
        self._machine.start()
        await self._reporter.__aenter__()
        journal.write(records.SessionRunning(state=self._machine.state.value))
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
