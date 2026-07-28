"""Wire the components and run the analysis/decision loop."""

from __future__ import annotations

import asyncio
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass

from . import journal
from .audio import frames_for
from .audio.capture import AudioSource, AudioStalled
from .audio.levels import NoiseFloorTracker, band_rms_dbfs
from .audio.sampler import build_sample
from .catalog.discogs import Collection, Match
from .catalog.durations import DurationCache
from .catalog.refresh import CollectionRefresher
from .config import Config
from .identify.acrcloud import AcrClient
from .journal import records
from .journal.segments import Segmenter
from .models import Identification, State, Transition
from .notify.events import Event, EventDispatcher
from .offload import to_thread
from .state.machine import StateMachine
from .state.tracker import Resume, Tracker

# The noise floor is what the system sounds like when nothing is playing, so it
# learns only in these states; otherwise inter-track gaps would inflate it
# until they no longer read as above-floor. run_out_groove learns too: a lifted
# needle's residual noise must become the floor or run-out never settles to
# idle, and a stylus left looping merely inflates the floor toward the groove
# noise until the run-out reads as silence and settles — which is what an
# unattended side end should do.
_FLOOR_LEARN_STATES = {State.IDLE, State.STOPPED, State.RUN_OUT_GROOVE}

# Each identify retry waits this much longer than the last (fractions of
# sample_s): back-to-back retries would all sample the same generic intro that
# just failed to fingerprint, but drifting too deep costs context latency.
_IDENTIFY_RETRY_GROWTH = 0.5
# Ceiling on that growth, so a budget large enough to span a whole track still
# samples it regularly rather than leaving minutes unexamined at the end.
_IDENTIFY_RETRY_MAX_S = 45.0

# How many times a resumed playback may push a due identification back before
# it fires anyway. Sampling the moment music returns would clip the quiet
# stretch that just interrupted it, but a track flapping in and out of quiet
# must not defer its identification forever: a contaminated clip that probably
# fails still beats never asking.
_MAX_IDENTIFY_DEFERRALS = 3

# Attempts a held gap waits for its arbitration before going out anyway.
# Identification keeps trying past this, but the events can't be withheld for
# the whole budget: a webhook minutes late is worse than one a later match
# corrects.
_ARBITRATION_MAX_ATTEMPTS = 3

# A run_out_groove must survive this long before we announce it: a last
# track's quiet fade can blip into run-out and right back (real blips revert
# within ~6 s), while a genuine run-out persists until the needle lifts
# (16 s+ across recorded sessions).
_RUN_OUT_CONFIRM_S = 12.0

# Levels per record while idle: one line a minute at the default stride,
# against one a second while a record plays.
_IDLE_LEVELS_PER_RECORD = 60

# How often a growing dropped-block count is worth another journal record.
# PortAudio can only count over/underruns on its callback thread, and they are
# the signal a USB interface, cable or power supply is on its way out — but a
# failing one drops blocks continuously, so the count is reported at a cadence
# rather than per block.
_OVERRUN_REPORT_INTERVAL_S = 60.0

# Observed-duration capture. A same-track re-seed may sharpen the start
# anchor a little (ACR offsets carry seconds of noise); moving it further
# means a capped or wrong-edit offset, and nothing the span measures can be
# trusted. The length range filters out nonsense spans.
_SPAN_ANCHOR_DRIFT_S = 10.0
_SPAN_MIN_S = 30.0
_SPAN_MAX_S = 40.0 * 60.0

# Backstop on a whole identify: the POST plus the collection match behind it.
# httpx2 bounds connecting, writing, reading and pooling separately, so a
# request that keeps just barely making progress can outlive `timeout_s`
# several times over without any one phase ever expiring. Four of them is
# what all four phases together are allowed to come to.
_IDENTIFY_DEADLINE_PHASES = 4

# How often a loop that stays behind says so. The first one goes out at once;
# after that the record is a symptom report, not a per-block counter.
_LOOP_BEHIND_REPORT_S = 60.0


@dataclass
class _PendingIdentify:
    """An identification waiting to run: when it's due and attempts so far."""

    due: float
    attempts: int = 0
    deferrals: int = 0  # times a resume pushed `due` back off a quiet stretch


@dataclass
class _InFlightIdentify:
    """An identification out on the network, and what it was asked about.

    ``captured_at`` fixes the clip in time, and ``epoch`` fixes the session
    it belongs to: an answer that comes back into a different one is about
    a record no longer on the turntable.
    """

    task: asyncio.Task
    attempt: int
    captured_at: float
    epoch: int


@dataclass
class _PlaySpan:
    """One track's playback being measured for an observed duration."""

    release_id: int
    position: str
    started_at: float
    fingerprinted: bool  # start anchor derives from an ACR play offset


@dataclass
class _HeldGap:
    """A gap held back until it proves real.

    Quiet passages can misread as gaps; if the same track resumes, neither
    the gap nor the resume is worth telling the sinks about.
    """

    transition: Transition
    since: float  # monotonic gap onset
    # The resume held with the gap when local tracking can't judge it; the
    # identification arbitrates.
    resume: Transition | None = None
    # An identification the hold paused, waiting to learn whether the gap
    # was real (drop it) or spurious (resume it).
    interrupted: _PendingIdentify | None = None


@dataclass
class _Unmatched:
    """An identification awaiting a collection that might yet contain it."""

    ident: Identification
    # The collection generation it failed against; a later one is worth
    # re-matching against.
    generation: int


@dataclass
class _HeldRunOut:
    """A run-out held until it survives its confirmation window; a
    reversion to playing within it was a quiet fade, not the run-out."""

    transition: Transition
    since: float


class Orchestrator:
    def __init__(
        self,
        config: Config,
        source: AudioSource,
        collection: Collection,
        acr: AcrClient,
        events: EventDispatcher,
        durations: DurationCache | None = None,
        refresher: CollectionRefresher | None = None,
        segments: Segmenter | None = None,
    ):
        self._config = config
        self._source = source
        self._collection = collection
        self._acr = acr
        self._events = events
        self._durations = durations
        self._refresher = refresher
        self._segments = segments
        # An identification no collection release matched, held while the
        # collection re-fetches in case the record is simply a new one.
        self._unmatched: _Unmatched | None = None
        # The current track's measurement toward an observed duration.
        self._span: _PlaySpan | None = None
        self._machine = StateMachine(config.state)
        self._tracker = Tracker()
        self._floor = NoiseFloorTracker(
            quiet_threshold_dbfs=config.state.silence_threshold_dbfs
        )
        self._running = False
        # Level blocks accumulate into one journal record per second; per-block
        # records would be most of the file's size for no added fidelity.
        self._level_batch: list[float] = []
        # Blocks awaiting aggregation into one journaled level, and how many
        # of them go into each (one, except while idle).
        self._level_group: list[float] = []
        self._level_stride = 1
        self._blocks_per_level_record = max(1, round(1000 / config.audio.block_ms))
        # The dropped-block count last journaled, and when.
        self._overruns_reported = 0
        self._overruns_reported_at = 0.0
        # Identification waits until the ring buffer holds a full sample of
        # actual music; identifying at the playing transition would send ACR
        # mostly pre-music audio (lead-in groove, needle drop).
        self._pending_identify: _PendingIdentify | None = None
        self._pending_gap: _HeldGap | None = None
        self._pending_run_out: _HeldRunOut | None = None
        # Context already overrun-checked, so one overrun triggers one
        # re-identify per track (a long outro must not retrigger forever).
        self._overrun_checked: tuple[int, int] | None = None
        # Context a verify already confirmed: further ambiguous resumes for
        # the same track are same-track without asking ACR again (a long
        # quiet tail must not burn a verify call per false gap).
        self._verified_same: tuple[int, int] | None = None
        # Releases whose tracklist has been journaled this session.
        self._journaled_releases: set[int] = set()
        # An identification out on the network, if any.
        self._in_flight: _InFlightIdentify | None = None
        # What the session believes it is playing, as a number that changes
        # whenever that belief is replaced. An answer stamped with an older
        # one arrived too late to be about anything still on the turntable.
        self._epoch = 0
        # The last observed duration being written to disk. Held so the task
        # isn't collected mid-write, and so each write waits for the one
        # before it rather than racing it through the same file.
        self._duration_write: asyncio.Task | None = None

    # -- identification -------------------------------------------------------

    async def _submit_identify(self, now: float, *, attempt: int = 0) -> None:
        """Send a clip to ACR, and leave the answer to :meth:`_apply_identify`.

        Only the clip and the moment it was taken cross into the task: it
        must not read anything the loop can change while it runs, since by
        the time it returns the needle may be somewhere else entirely.
        """
        # Retries send the whole ring: a longer clip gives ACR more melodic
        # structure to discriminate with, and by retry time the ring holds
        # only music. The first attempt stays at sample_s; a longer clip that
        # early would reach back into the needle drop.
        seconds = (
            self._config.audio.sample_s if attempt == 0 else self._config.audio.ring_s
        )
        # A 301-tap convolution and a resample: tens of milliseconds, which is
        # most of a block on a Pi.
        wav = await to_thread(build_sample, self._source, seconds=seconds)
        clip_end = journal.elapsed(now)
        journal.write(
            records.IdentifyRequest(
                attempt=attempt + 1,
                seconds=seconds,
                clip_start_t=round(clip_end - seconds, 3),
                clip_end_t=clip_end,
                bytes=len(wav),
            )
        )
        self._in_flight = _InFlightIdentify(
            task=asyncio.create_task(
                self._ask_acr(wav, self._preferred_context()), name="identify"
            ),
            attempt=attempt,
            captured_at=now,
            epoch=self._epoch,
        )

    async def _ask_acr(
        self, wav: bytes, prefer: tuple[int, int] | None
    ) -> tuple[Identification | None, Match | None]:
        """The whole round trip: fingerprint the clip, then match it.

        Both halves are slow — one on the network, one a fuzzy match over
        the collection — and neither touches anything the loop owns.
        """
        deadline = self._config.acr.timeout_s * _IDENTIFY_DEADLINE_PHASES
        ident = await asyncio.wait_for(self._acr.identify(wav), deadline)
        if ident is None:
            return None, None
        match = await to_thread(
            self._collection.match,
            ident,
            self._config.discogs.match_threshold,
            # An ambiguous fingerprint (title-variant tie) defers to where
            # local tracking said we were when the clip was taken.
            prefer=prefer,
        )
        return ident, match

    async def _accept_identification(
        self,
        ident: Identification | None,
        match: Match | None,
        *,
        attempt: int,
        captured_at: float,
    ) -> bool:
        """Weigh what ACR said and seed the tracker. Returns success.

        Runs on the loop, so everything it consults — the playhead, the held
        gap, the journal's own file — is what the session believes *now*,
        not what it believed when the clip went out.
        """
        if ident is None:
            journal.write(records.IdentifyNoMatch(attempt=attempt + 1))
            return False
        # Owning the record is a strong prior: a weak fingerprint that also
        # matches the collection clears a lower score bar.
        min_score = (
            self._config.acr.min_score_in_collection
            if match is not None
            else self._config.acr.min_score
        )
        if ident.score is not None and ident.score < min_score:
            journal.write(
                records.IdentifyBelowMinScore(
                    artist=ident.artist,
                    title=ident.title,
                    score=ident.score,
                    min_score=min_score,
                    in_collection=match is not None,
                )
            )
            return False
        if match is None:
            journal.write(
                records.IdentifyNoCollectionMatch(
                    artist=ident.artist, title=ident.title, score=ident.score
                )
            )
            # A confident fingerprint for a record the collection doesn't have
            # is what a record bought since startup looks like. Ask for the
            # collection's new additions and keep the identification: if the
            # record turns up, it can be matched without spending another ACR
            # call, while this side is still playing.
            self._await_new_releases(ident)
            return False
        if ident.score is not None and ident.score < self._config.acr.min_score:
            if not self._reachable_from_playhead(match):
                journal.write(
                    records.IdentifyRejectedUnreachable(
                        score=ident.score,
                        matched=match.track.position,
                        playhead=self._tracker.now_playing.track.position,
                    )
                )
                return False
            journal.write(
                records.IdentifyAcceptedLowScore(
                    score=ident.score, position=match.track.position
                )
            )
        # Anchored to when the clip was taken, never to when the answer came
        # back: ACR's play offset is measured against the clip, so seeding
        # from the return would push the track's start later by the whole
        # round trip and drag the playhead, the end-of-side signal and every
        # observed duration along with it.
        self._accept(match, ident, captured_at)
        return True

    def _accept(self, match: Match, ident: Identification, now: float) -> None:
        # A new belief about what is playing; anything still out on the
        # network was asked about the old one.
        self._epoch += 1
        # Something matched, so an earlier unmatched identification is stale;
        # re-seeding from it once the collection grows would undo this.
        self._unmatched = None
        if self._segments is not None and self._segments.identified(
            match.release, match.track
        ):
            # A new journal file, holding nothing of what earlier ones did.
            self._journaled_releases.clear()
        if match.release.discogs_id not in self._journaled_releases:
            # Once per release per session: the tracklist in force is what the
            # whole timing model rests on, and it is all a replay needs.
            self._journaled_releases.add(match.release.discogs_id)
            journal.write(records.CollectionRelease.of(match.release))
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

    async def _announce_seed(
        self, now: float, context_before: tuple[int, int] | None
    ) -> None:
        """Settle spans and events for a seed that just landed."""
        self._note_seed(context_before)
        if await self._resolve_held_resume(now, context_before):
            return
        # Send a playing update when identification changed what's known:
        # first context after a bare playing event, or a corrected track.
        # A verify that confirms the current track needs no update; further
        # ambiguity on that track won't re-ask ACR.
        if self._context_key() != context_before:
            await self._emit(Transition.now(State.PLAYING, State.PLAYING), now)
        elif context_before is not None:
            self._verified_same = context_before

    # -- unrecognized records -------------------------------------------------

    def _await_new_releases(self, ident: Identification) -> None:
        if self._refresher is None or not self._refresher.request_additions():
            return
        journal.write(
            records.CollectionAwaitingNew(artist=ident.artist, title=ident.title)
        )
        self._unmatched = _Unmatched(ident=ident, generation=self._refresher.generation)

    async def _poll_new_releases(self, now: float) -> None:
        """Re-match an unrecognized identification against a grown collection."""
        unmatched = self._unmatched
        if unmatched is None or self._refresher is None:
            return
        if self._machine.state is not State.PLAYING:
            # Whatever was playing is over; the identification is stale.
            self._unmatched = None
            return
        if self._refresher.generation == unmatched.generation:
            return
        self._unmatched = None
        match = self._collection.match(
            unmatched.ident,
            self._config.discogs.match_threshold,
            prefer=self._preferred_context(),
        )
        if match is None:
            return
        context_before = self._context_key()
        self._accept(match, unmatched.ident, now)
        self._pending_identify = None
        await self._announce_seed(now, context_before)

    # -- observed durations ---------------------------------------------------

    def _begin_span(self) -> None:
        now_playing = self._tracker.now_playing
        if now_playing is None:
            self._span = None
            return
        self._span = _PlaySpan(
            release_id=now_playing.release.discogs_id,
            position=now_playing.track.position,
            started_at=now_playing.started_at,
            fingerprinted=now_playing.acrid is not None,
        )

    def _refresh_span(self) -> None:
        """A same-track re-seed moved the start anchor: adopt or distrust it."""
        span, now_playing = self._span, self._tracker.now_playing
        if span is None or now_playing is None:
            return
        drift = abs(now_playing.started_at - span.started_at)
        if drift > _SPAN_ANCHOR_DRIFT_S:
            span.fingerprinted = False
        elif not span.fingerprinted:
            # A local advance's rough anchor, confirmed and sharpened by ACR.
            span.started_at = now_playing.started_at
            span.fingerprinted = True

    def _finish_span(self, end_anchor: float | None) -> None:
        span = self._span
        self._span = None
        if (
            span is None
            or end_anchor is None
            or self._durations is None
            or not span.fingerprinted
        ):
            return
        observed_s = end_anchor - span.started_at
        if not (_SPAN_MIN_S <= observed_s <= _SPAN_MAX_S):
            return
        observed_ms = int(observed_s * 1000)
        self._record_duration(span.release_id, span.position, observed_ms)
        journal.write(
            records.DurationObserved(
                release_id=span.release_id,
                position=span.position,
                observed_ms=observed_ms,
            )
        )

    def _record_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Cache an observed duration without waiting for the disk.

        The write rewrites the whole cache and fsyncs it, which is not
        something a track boundary should stop to do. Each write waits for
        the one before it instead of racing it through the same file.
        """
        if self._durations is None:
            return
        previous = self._duration_write
        durations = self._durations

        async def write() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            await to_thread(durations.record, release_id, position, observed_ms)

        self._duration_write = asyncio.create_task(write(), name="durations")

    def _note_seed(self, context_before: tuple[int, int] | None) -> None:
        """Update duration spans for what an identification just seeded."""
        if self._context_key() == context_before:
            self._refresh_span()
            return
        if context_before is not None:
            # The previous track ended where ACR put the new track's start.
            # Boundary-to-boundary matches how published durations are cut,
            # and unlike the held gap's onset it can't be dragged early by
            # a quiet tail's false gaps folding into the real one.
            self._finish_span(self._tracker.now_playing.started_at)
        self._begin_span()

    def _schedule_identify(
        self, now: float, reason: str, *, delay: float | None = None
    ) -> None:
        if delay is None:
            delay = self._config.audio.sample_s
        journal.write(records.IdentifyScheduled(reason=reason, delay_s=delay))
        self._pending_identify = _PendingIdentify(due=now + delay)

    def _defer_identify(self, now: float) -> None:
        """Hold a due identification back until the ring refills with music.

        A pending identification keeps its due time across the quiet stretch
        that interrupted it, so by the time playback resumes the clip it would
        send is mostly that silence and the audio before it. Wait a full
        sample instead — but only so many times, or a flapping track could
        defer its identification for the whole side.
        """
        pending = self._pending_identify
        if pending is None or pending.deferrals >= _MAX_IDENTIFY_DEFERRALS:
            return
        deferred = now + self._config.audio.sample_s
        if deferred <= pending.due:
            return
        pending.due = deferred
        pending.deferrals += 1
        journal.write(
            records.IdentifyDeferred(
                deferrals=pending.deferrals, delay_s=self._config.audio.sample_s
            )
        )

    def _cancel_identify(self, reason: str) -> None:
        """Drop an identification the session has moved past.

        A clip already sent cannot be recalled or paused, and what comes
        back describes audio from before whatever just happened. Cancelling
        costs the one ACR call; keeping it risks seeding the tracker from
        the wrong side of a track boundary.
        """
        flight = self._in_flight
        if flight is None:
            return
        self._in_flight = None
        if flight.task.done():
            # Cancelling a task that already came back does nothing, so an
            # error it carries would go unretrieved and surface only as a
            # stray warning at collection, with no record behind it.
            self._journal_flight_error(flight)
        else:
            flight.task.cancel()
        journal.write(records.WorkStale(work="identify", reason=reason))
        # The call was spent whether or not its answer was any use. Leaving
        # the budget untouched would let a side that keeps flapping quiet
        # cancel and re-schedule forever, one ACR call a flap, never reaching
        # the cap that exists to stop exactly that.
        if self._pending_identify is not None:
            self._pending_identify.attempts = flight.attempt + 1

    def _journal_flight_error(self, flight: _InFlightIdentify) -> None:
        if flight.task.cancelled():
            return
        error = flight.task.exception()
        if error is None:
            return
        journal.write(
            records.WorkFailed(
                work="identify",
                error=repr(error),
                traceback="".join(traceback.format_exception(error)),
            )
        )

    async def _poll_identify(self, now: float) -> None:
        """Send a due identification, if one isn't already out."""
        pending = self._pending_identify
        if (
            pending is None
            or self._in_flight is not None
            or self._machine.state is not State.PLAYING
            or now < pending.due
        ):
            return
        cool_off_s = self._acr.cool_off_remaining_s
        if cool_off_s > 0:
            # ACR is refusing us and no call will be made, so this must not
            # spend an attempt: a budget burned on calls that never happened
            # leaves the track unidentified even once the cool-off lifts.
            # Wait it out with the budget intact instead.
            pending.due = now + cool_off_s
            journal.write(records.IdentifyCoolingOff(remaining_s=round(cool_off_s, 1)))
            return
        await self._submit_identify(now, attempt=pending.attempts)

    async def _apply_identify(self, now: float) -> None:
        """Act on an identification that has come back."""
        flight = self._in_flight
        if flight is None or not flight.task.done():
            return
        self._in_flight = None
        if flight.epoch != self._epoch:
            # The needle moved while this was out: the answer is about a
            # record the session has already stopped believing in.
            journal.write(records.WorkStale(work="identify", reason="epoch"))
            return
        try:
            ident, match = flight.task.result()
        except TimeoutError:
            deadline = self._config.acr.timeout_s * _IDENTIFY_DEADLINE_PHASES
            journal.write(records.WorkTimedOut(work="identify", waited_s=deadline))
            ident, match = None, None
        except asyncio.CancelledError:
            return
        # Read here rather than at submit: this is what the session believed
        # in the instant before the seed lands, which is the only reading
        # that makes "the identification changed our mind" mean anything.
        context_before = self._context_key()
        accepted = await self._accept_identification(
            ident, match, attempt=flight.attempt, captured_at=flight.captured_at
        )
        pending = self._pending_identify
        if accepted:
            self._pending_identify = None
            await self._announce_seed(now, context_before)
            return
        if pending is None:
            return  # nothing is waiting on this any more
        pending.attempts += 1
        if pending.attempts >= self._config.acr.identify_max_attempts:
            journal.write(records.IdentifyGaveUp(attempts=pending.attempts))
            self._pending_identify = None
            # With no verdict coming, a held gap can't be proven spurious;
            # emitting beats swallowing a real one.
            await self._flush_pending_gap(now)
        else:
            if pending.attempts >= _ARBITRATION_MAX_ATTEMPTS:
                # Out of patience: send the held events and let a later match
                # correct the track with a playing update.
                await self._flush_pending_gap(now)
            # Growing spacing drifts later attempts past a fingerprint-hostile
            # intro and into the track proper; the cap keeps the tail of a long
            # budget sampling regularly rather than trailing off.
            pending.due = now + min(
                self._config.audio.sample_s
                * (1 + _IDENTIFY_RETRY_GROWTH * pending.attempts),
                _IDENTIFY_RETRY_MAX_S,
            )

    def _check_overrun(self, now: float) -> None:
        """Catch gapless track transitions the level signal can't see.

        When the playhead runs well past the current track's expected end
        with no gap detected, the next track has probably segued in
        unnoticed: re-identify once (per track) to resync.
        """
        if (
            self._machine.state is not State.PLAYING
            or self._pending_identify is not None
        ):
            return
        now_playing = self._tracker.now_playing
        if now_playing is None or now_playing.track.duration_ms is None:
            return
        key = self._context_key()
        if self._overrun_checked == key:
            return
        overrun_ms = self._config.acr.overrun_grace_s * 1000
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
                    grace_s=self._config.acr.overrun_grace_s,
                )
            )
            self._overrun_checked = key
            # The ring already holds current music; identify immediately.
            self._schedule_identify(now, "overrun", delay=0)

    # -- per-transition handling ----------------------------------------------

    async def _handle(self, transition: Transition, now: float) -> None:
        target = transition.next

        if transition.prev is State.IDLE and self._segments is not None:
            # A needle went down on something. Hold the journal until an
            # identification says whether it is the next side of the record
            # the open file already holds, or a different record entirely.
            self._segments.playback_began(now)

        if target is State.PLAYING:
            # Music is back. Any identification still carrying a due time from
            # before the quiet stretch would sample straight through it.
            self._defer_identify(now)

        if target is State.SILENCE and transition.prev is State.PLAYING:
            if self._pending_gap is not None:
                # Quiet again while a held gap is being arbitrated: the brief
                # music burst wasn't worth reporting, so the new quiet
                # continues the original held gap; the arbitrating
                # identification keeps its schedule, or a very quiet next
                # track (each flap re-deferring it) could starve it forever.
                self._pending_gap.resume = None
                journal.write(records.GapContinued())
                return
            # Hold the gap event until it proves real: the resume decides.
            # An in-flight identification pauses with it; a real gap makes the
            # clip stale, a spurious one resumes it against fresh audio.
            # An identification already on the network sent pre-gap audio and
            # cannot be paused with the rest. Drop it; a spurious gap resumes
            # the schedule below against fresh audio, on what is left of the
            # budget the dropped call has already been charged to.
            self._cancel_identify("gap")
            self._pending_gap = _HeldGap(
                transition=transition, since=now, interrupted=self._pending_identify
            )
            self._pending_identify = None
            journal.write(records.GapHeld())
            return

        if target is State.PLAYING and transition.prev is State.SILENCE:
            gap = self._pending_gap
            interrupted = gap.interrupted if gap is not None else None
            if gap is not None:
                gap.interrupted = None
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
            undecidable = (
                result is Resume.REIDENTIFY and self._tracker.now_playing is None
            ) or result is Resume.VERIFY_BOUNDARY
            if undecidable and gap is not None:
                # Local tracking can't judge this resume: no context at all,
                # or a boundary-looking resume against a seeded duration that
                # may belong to a different edit. Keep holding both events
                # and let the identification arbitrate. An arbitration already
                # scheduled before a quiet flap keeps its due time.
                gap.resume = transition
                journal.write(records.GapArbitrating(resume=result.name))
                if self._pending_identify is None:
                    self._schedule_identify(now, "arbitrate")
                return
            if result in (Resume.SAME_TRACK, Resume.VERIFY) and gap is not None:
                # The same track (probably) resumed: externally nothing
                # happened, so emit neither the gap nor the resume. When it's
                # only probable, ACR arbitrates; a confirmed track change
                # then goes out as a playing update.
                self._pending_gap = None
                # The verified-same guard assumes durations judge later
                # resumes; with no timing model every resume is VERIFY, so
                # honouring it would silence the rest of the side.
                duration_known = (
                    self._tracker.now_playing is not None
                    and self._tracker.now_playing.track.duration_ms is not None
                )
                if result is Resume.VERIFY and (
                    not duration_known or self._verified_same != self._context_key()
                ):
                    self._schedule_identify(now, "verify")
                elif interrupted is not None:
                    # The spurious gap paused an identification: resume it
                    # against post-gap audio, on what is left of its budget.
                    if interrupted.attempts >= self._config.acr.identify_max_attempts:
                        journal.write(
                            records.IdentifyGaveUp(attempts=interrupted.attempts)
                        )
                    else:
                        journal.write(
                            records.IdentifyScheduled(
                                reason="resumed", delay_s=self._config.audio.sample_s
                            )
                        )
                        self._pending_identify = _PendingIdentify(
                            due=now + self._config.audio.sample_s,
                            attempts=interrupted.attempts,
                        )
                journal.write(records.GapSuppressed(resume=result.name))
                return
            if result is Resume.ADVANCED:
                # The advance anchors the next track at this resume; the
                # previous track's span ends at the same boundary.
                self._finish_span(now)
                self._begin_span()
            await self._flush_pending_gap(now)
            if result is Resume.REIDENTIFY:
                # Divergence or unseeded tracker: re-identify.
                self._schedule_identify(now, "reidentify")
            elif (
                result is Resume.ADVANCED
                and self._tracker.now_playing is not None
                and self._tracker.now_playing.track.duration_ms is None
            ):
                # Advanced into a track with no duration: nothing to track
                # locally with, so spend its one identify now; the seed adopts
                # ACR's duration and re-arms the timing model.
                self._schedule_identify(now, "advanced_without_duration")
            await self._emit(transition, now)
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
                # Externally nothing happened; the context stands and the
                # in-flight identification (if any) keeps polling.
                self._pending_run_out = None
                journal.write(records.RunOutSuppressed())
                return
            # Leaving run-out any other way confirms it was real.
            await self._flush_pending_run_out(now)

        # Any other transition means a held gap was real; emit it first.
        await self._flush_pending_gap(now)
        if target is State.PLAYING:
            # Fresh needle drop / side flip: identify once music is captured.
            self._schedule_identify(now, "needle_down")
        else:
            # Playback context is gone; abandon any pending identification.
            # The current span too: run-out and stop anchors under-measure
            # deep fades, and a wrong trusted duration is worse than none.
            self._cancel_identify("playback_ended")
            self._pending_identify = None
            self._span = None

        if target is State.IDLE:
            # Fresh session: the same record played again gets fresh
            # overrun/verify checks along with a fresh tracker.
            journal.write(records.TrackerReset())
            self._tracker.reset()
            self._epoch += 1
            self._overrun_checked = None
            self._verified_same = None
            if self._segments is not None:
                # needle_down is the one way back to idle without music: the
                # onset was a false alarm, and nothing came off the shelf.
                self._segments.playback_ended(
                    played=transition.prev is not State.NEEDLE_DOWN
                )

        await self._emit(transition, now)

    def _context_key(self) -> tuple[int, int] | None:
        """Identity of the currently-tracked track, or None when unseeded."""
        now_playing = self._tracker.now_playing
        if now_playing is None:
            return None
        return (now_playing.release.discogs_id, now_playing.track.index)

    def _reachable_from_playhead(self, match: Match) -> bool:
        """Whether a match lands where the needle could actually have got to.

        Owning the record buys a weak fingerprint a lower score bar, but a weak
        fingerprint still picks the wrong *track* of the right release easily —
        most of all on a record that works one composer's themes over and over,
        where every track shares material. Local tracking knows the needle is
        either still on its track or has just crossed into the next one, so a
        weak match claiming anywhere else is outvoted by the playhead.

        Only a weak match is held to this: a confident fingerprint is allowed
        to say the needle moved somewhere unexpected, which is what a lift and
        re-drop mid-side looks like. Nothing is tracked after a side ends (the
        tracker resets at idle), so the next side starts unconstrained.
        """
        key = self._context_key()
        if key is None:
            return True
        release_id, index = key
        if match.release.discogs_id != release_id:
            # A different record went on; the playhead says nothing about it.
            return True
        return 0 <= match.track.index - index <= 1

    def _preferred_context(self) -> tuple[int, int] | None:
        """Where local tracking expects the identification to land.

        While a boundary-looking resume is being arbitrated the likeliest
        answer is the next track, not the one whose expected end the
        playhead just crossed.
        """
        key = self._context_key()
        gap = self._pending_gap
        if key is not None and gap is not None and gap.resume is not None:
            return (key[0], key[1] + 1)
        return key

    async def _poll_run_out(self, now: float) -> None:
        """Announce a held run-out once it has survived its window."""
        run_out = self._pending_run_out
        if run_out is None or now - run_out.since < _RUN_OUT_CONFIRM_S:
            return
        await self._flush_pending_run_out(now)
        # Playback context is over; abandon any pending identification.
        self._cancel_identify("run_out")
        self._pending_identify = None

    async def _flush_pending_run_out(self, now: float) -> None:
        run_out = self._pending_run_out
        if run_out is None:
            return
        self._pending_run_out = None
        journal.write(records.RunOutConfirmed())
        # The gap that led into the run-out was real; it goes first.
        await self._flush_pending_gap(now)
        await self._emit(run_out.transition, now)
        # The side is over; its last track gets no observed duration:
        # run-out anchors under-measure deep fades.
        self._span = None

    async def _flush_pending_gap(self, now: float) -> None:
        gap = self._pending_gap
        if gap is None:
            return
        self._pending_gap = None
        journal.write(records.GapFlushed(with_resume=gap.resume is not None))
        await self._emit(gap.transition, now)
        if gap.resume is not None:
            await self._emit(gap.resume, now)

    async def _resolve_held_resume(
        self, now: float, context_before: tuple[int, int] | None
    ) -> bool:
        """Arbitrate a held gap+resume once an identification has seeded.

        With prior context (a boundary-looking resume against a seeded
        duration), the fingerprint decides: a different track means the gap
        was real. With none, the play offset decides: a track that was
        already playing when the gap began makes it an intra-track quiet
        passage. A real gap emits both held events, the resume carrying the
        fresh context; a spurious one drops both, leaving the context change
        to go out as an ordinary playing update. Returns True when the held
        events went out.
        """
        gap = self._pending_gap
        if gap is None or gap.resume is None:
            return False
        if context_before is not None:
            spurious = self._context_key() == context_before
        else:
            spurious = self._tracker.now_playing.started_at <= gap.since
        if spurious:
            self._pending_gap = None
            journal.write(records.GapSuppressed(resume=None, held=True))
            return False
        if context_before is not None:
            # The fingerprint just confirmed the new track: further
            # ambiguous resumes on it are same-track without asking again.
            self._verified_same = self._context_key()
        await self._flush_pending_gap(now)
        return True

    async def _emit(self, transition: Transition, now: float) -> None:
        # Only a playing event carries track context; every other state means
        # nothing is playing, and the last context lives in previous_event.
        if transition.next is State.PLAYING:
            event_data = self._tracker.current_snapshot(now=now)
        else:
            event_data = None
        await self._events.dispatch(
            Event(
                state=transition.next,
                previous_state=transition.prev,
                occurred_at=transition.at,
                now_playing=event_data,
            )
        )

    # -- run loop -------------------------------------------------------------

    def _record_level(self, level: float, floor: float | None) -> None:
        """Accumulate the level trace, journaling one record per second.

        The floor and state are sampled at the batch's last block: both move
        far slower than a block, and per-block copies would double the file.

        Idle is traced coarsely (see :meth:`_level_shape`), so the record on
        the turntable is what a journal's size is spent on rather than the
        days of quiet either side of it.
        """
        if not self._config.journal.levels:
            return
        stride, per_record = self._level_shape()
        if stride != self._level_stride:
            # The resolution changed: close the batch off at the old one
            # rather than write a record whose block_ms fits half of it.
            self._flush_levels(floor)
            self._level_stride = stride
        self._level_group.append(level)
        if len(self._level_group) < stride:
            return
        # The loudest block of the group, not the mean: the trace exists to
        # show what crossed a threshold, and averaging a needle drop into the
        # silence around it hides the one thing worth seeing at this
        # resolution.
        self._level_batch.append(round(max(self._level_group), 1))
        self._level_group.clear()
        if len(self._level_batch) >= per_record:
            self._flush_levels(floor)

    def _level_shape(self) -> tuple[int, int]:
        """Blocks per journaled level, and levels per record.

        Playing is traced at full resolution, one record per second. Idle is
        the state a turntable spends its months in, and tracing it per block
        costs ~12 MB a day to say the room was quiet; one level per
        ``idle_level_s`` is enough to show a needle drop that never became
        music, which is the only thing anyone reads an idle trace for.
        """
        if self._machine.state is not State.IDLE:
            return 1, self._blocks_per_level_record
        stride = max(
            1,
            round(
                self._config.journal.idle_level_s * 1000 / self._config.audio.block_ms
            ),
        )
        return stride, _IDLE_LEVELS_PER_RECORD

    def _report_overruns(self, now: float) -> None:
        """Journal the source's dropped-block count while it keeps growing."""
        total = self._source.overruns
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

    def _flush_levels(self, floor: float | None) -> None:
        if self._level_group:
            self._level_batch.append(round(max(self._level_group), 1))
            self._level_group.clear()
        if not self._level_batch:
            return
        journal.write(
            records.Levels(
                # The record's own resolution, so a reader needs nothing else
                # to lay its levels back on the run's time base.
                block_ms=self._config.audio.block_ms * self._level_stride,
                dbfs=tuple(self._level_batch),
                floor=None if floor is None else round(floor, 1),
                state=self._machine.state.value,
            )
        )
        self._level_batch.clear()

    def stop(self) -> None:
        self._running = False

    async def begin(self) -> None:
        """Open the source and the sinks, ready for the first :meth:`step`."""
        self._source.start()
        await self._events.start()
        self._running = True
        journal.write(records.SessionRunning(state=self._machine.state.value))

    async def end(self) -> None:
        """Close what :meth:`begin` opened, flushing the level trace."""
        self._running = False
        self._cancel_identify("shutdown")
        if self._duration_write is not None:
            # A duration measured seconds before a shutdown is still worth
            # keeping, and the write is one small file.
            await asyncio.gather(self._duration_write, return_exceptions=True)
            self._duration_write = None
        self._flush_levels(self._floor.floor_dbfs if self._floor.learned else None)
        self._source.stop()
        await self._events.stop()

    async def step(
        self, now: float, *, heartbeat: Callable[[], None] | None = None
    ) -> None:
        """Measure one block, act on it, and poll everything time-driven."""
        cfg = self._config
        block_frames = frames_for(cfg.audio.block_ms / 1000, self._source.sample_rate)
        frame = self._source.read_latest(block_frames)
        level = band_rms_dbfs(frame, cfg.audio.sample_rate)
        if self._machine.state in _FLOOR_LEARN_STATES:
            self._floor.update(level)
        floor = self._floor.floor_dbfs if self._floor.learned else None
        self._record_level(level, floor)
        transition = self._machine.step(
            level,
            floor,
            now,
            at_end_of_side=self._tracker.at_end_of_side(now=now),
            near_track_end=self._tracker.near_track_end(now=now),
        )
        if transition is not None:
            journal.write(
                records.StateTransition(
                    prev=transition.prev.value,
                    next=transition.next.value,
                    at=transition.at.isoformat(),
                    level_dbfs=level,
                    floor=floor,
                )
            )
            await self._handle(transition, now)
        if heartbeat is not None:
            # Reached only by a step that measured a frame and acted on it,
            # which is what the service manager is watching for. Sent here
            # rather than at the foot of the step so that the one part that
            # blocks on the network starts with the whole watchdog deadline
            # ahead of it.
            heartbeat()
        await self._apply_identify(now)
        await self._poll_identify(now)
        await self._poll_new_releases(now)
        self._check_overrun(now)
        await self._poll_run_out(now)
        if self._segments is not None:
            self._segments.poll(now)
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
                if self._source.stalled:
                    raise AudioStalled("no audio from the capture device")
                # Stop cleanly when a finite file source is exhausted.
                if self._source.finished:
                    journal.write(records.SourceExhausted())
                    break
                # Sleep to the next frame's deadline rather than for a whole
                # period: sleeping a full period *after* the work means every
                # frame costs a period plus however long the frame took, so
                # the loop always runs slower than the audio it is measuring.
                deadline += period
                behind = time.monotonic() - deadline
                if behind > period:
                    # A busy Pi put us well behind. Catching up would only
                    # re-read audio already analyzed, so pick the cadence up
                    # again from here — journaled, because falling behind is
                    # exactly the symptom the concurrent identify removed, and
                    # a run with none of these is the proof it stayed removed.
                    # Rationed, though: a Pi loaded enough to stay behind is
                    # behind on every block, and a warning per block is a
                    # write and a terminal line making the loop later still.
                    if time.monotonic() >= report_behind_at:
                        journal.write(records.LoopBehind(behind_s=behind))
                        report_behind_at = time.monotonic() + _LOOP_BEHIND_REPORT_S
                    deadline = time.monotonic()
                # Always yield, even with nothing left to wait for: a loop
                # that only ever runs its own step never lets the tasks it
                # started — the identify, the sinks — run at all.
                await asyncio.sleep(max(0.0, -behind))
        finally:
            await self.end()
