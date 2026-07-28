"""Wire the components and run the analysis/decision loop."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .audio import frames_for
from .audio.capture import AudioSource, AudioStalled
from .audio.levels import NoiseFloorTracker, band_rms_dbfs
from .audio.sampler import build_sample
from .catalog.discogs import Collection, Match
from .catalog.durations import DurationCache
from .catalog.refresh import CollectionRefresher
from .config import Config
from .identify.acrcloud import AcrClient
from .models import Identification, State, Transition
from .notify.events import Event, EventDispatcher
from .state.machine import StateMachine
from .state.tracker import Resume, Tracker

log = logging.getLogger("record_keeper")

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

# Observed-duration capture. A same-track re-seed may sharpen the start
# anchor a little (ACR offsets carry seconds of noise); moving it further
# means a capped or wrong-edit offset, and nothing the span measures can be
# trusted. The length range filters out nonsense spans.
_SPAN_ANCHOR_DRIFT_S = 10.0
_SPAN_MIN_S = 30.0
_SPAN_MAX_S = 40.0 * 60.0


@dataclass
class _PendingIdentify:
    """An identification waiting to run: when it's due and attempts so far."""

    due: float
    attempts: int = 0
    deferrals: int = 0  # times a resume pushed `due` back off a quiet stretch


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
    ):
        self._config = config
        self._source = source
        self._collection = collection
        self._acr = acr
        self._events = events
        self._durations = durations
        self._refresher = refresher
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

    # -- identification -------------------------------------------------------

    def _identify(self, now: float, *, attempt: int = 0) -> bool:
        """Sample, identify via ACR, and seed the tracker. Returns success."""
        # Retries send the whole ring: a longer clip gives ACR more melodic
        # structure to discriminate with, and by retry time the ring holds
        # only music. The first attempt stays at sample_s; a longer clip that
        # early would reach back into the needle drop.
        seconds = (
            self._config.audio.sample_s if attempt == 0 else self._config.audio.ring_s
        )
        wav = build_sample(self._source, seconds=seconds)
        ident = self._acr.identify(wav)
        if ident is None:
            log.info("ACR returned no match")
            return False
        match = self._collection.match(
            ident,
            self._config.discogs.match_threshold,
            # An ambiguous fingerprint (title-variant tie) defers to where
            # local tracking says we are.
            prefer=self._preferred_context(),
        )
        # Owning the record is a strong prior: a weak fingerprint that also
        # matches the collection clears a lower score bar.
        min_score = (
            self._config.acr.min_score_in_collection
            if match is not None
            else self._config.acr.min_score
        )
        if ident.score is not None and ident.score < min_score:
            # Log the guess: a correct one argues for a lower bar, a wrong
            # one means the bar is working and the audio/pressing is at fault.
            log.info(
                "ACR match below min score (%s < %s, %s): %s — %s",
                ident.score,
                min_score,
                "in collection" if match is not None else "not in collection",
                ident.artist,
                ident.title,
            )
            return False
        if match is None:
            log.info("No collection match for %s — %s", ident.artist, ident.title)
            # A confident fingerprint for a record the collection doesn't have
            # is what a record bought since startup looks like. Ask for the
            # collection's new additions and keep the identification: if the
            # record turns up, it can be matched without spending another ACR
            # call, while this side is still playing.
            self._await_new_releases(ident)
            return False
        if ident.score is not None and ident.score < self._config.acr.min_score:
            if not self._reachable_from_playhead(match):
                log.info(
                    "Low ACR score (%s) rejected — %s is not reachable from %s",
                    ident.score,
                    match.track.position,
                    self._tracker.now_playing.track.position,
                )
                return False
            log.info(
                "Low ACR score (%s) accepted — release is in the collection",
                ident.score,
            )
        self._accept(match, ident, now)
        return True

    def _accept(self, match: Match, ident: Identification, now: float) -> None:
        # Something matched, so an earlier unmatched identification is stale;
        # re-seeding from it once the collection grows would undo this.
        self._unmatched = None
        self._tracker.seed(match, ident, now=now)
        log.info(
            "Identified %s — %s (%s)",
            match.release.artist,
            match.track.title,
            match.track.position,
        )

    def _announce_seed(
        self, now: float, context_before: tuple[int, int] | None
    ) -> None:
        """Settle spans and events for a seed that just landed."""
        self._note_seed(context_before)
        if self._resolve_held_resume(now, context_before):
            return
        # Send a playing update when identification changed what's known:
        # first context after a bare playing event, or a corrected track.
        # A verify that confirms the current track needs no update; further
        # ambiguity on that track won't re-ask ACR.
        if self._context_key() != context_before:
            self._emit(Transition.now(State.PLAYING, State.PLAYING), now)
        elif context_before is not None:
            self._verified_same = context_before

    # -- unrecognized records -------------------------------------------------

    def _await_new_releases(self, ident: Identification) -> None:
        if self._refresher is None or not self._refresher.request_additions():
            return
        self._unmatched = _Unmatched(ident=ident, generation=self._refresher.generation)

    def _poll_new_releases(self, now: float) -> None:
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
        self._announce_seed(now, context_before)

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
        self._durations.record(span.release_id, span.position, int(observed_s * 1000))
        log.debug("Observed %s at %.1fs", span.position, observed_s)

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

    def _schedule_identify(self, now: float, *, delay: float | None = None) -> None:
        if delay is None:
            delay = self._config.audio.sample_s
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

    def _poll_identify(self, now: float) -> None:
        """Run a due identification; retry later or give up on failure."""
        pending = self._pending_identify
        if (
            pending is None
            or self._machine.state is not State.PLAYING
            or now < pending.due
        ):
            return
        context_before = self._context_key()
        if self._identify(now, attempt=pending.attempts):
            self._pending_identify = None
            self._announce_seed(now, context_before)
            return
        pending.attempts += 1
        if pending.attempts >= self._config.acr.identify_max_attempts:
            log.warning("Giving up identification after %d attempts", pending.attempts)
            self._pending_identify = None
            # With no verdict coming, a held gap can't be proven spurious;
            # emitting beats swallowing a real one.
            self._flush_pending_gap(now)
        else:
            if pending.attempts >= _ARBITRATION_MAX_ATTEMPTS:
                # Out of patience: send the held events and let a later match
                # correct the track with a playing update.
                self._flush_pending_gap(now)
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
            log.info(
                "%s overran its expected duration with no gap; re-identifying",
                now_playing.track.title,
            )
            self._overrun_checked = key
            # The ring already holds current music; identify immediately.
            self._schedule_identify(now, delay=0)

    # -- per-transition handling ----------------------------------------------

    def _handle(self, transition: Transition, now: float) -> None:
        target = transition.next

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
                log.debug("Gap resumed; still holding the original")
                return
            # Hold the gap event until it proves real: the resume decides.
            # An in-flight identification pauses with it; a real gap makes the
            # clip stale, a spurious one resumes it against fresh audio.
            self._pending_gap = _HeldGap(
                transition=transition, since=now, interrupted=self._pending_identify
            )
            self._pending_identify = None
            log.debug("Holding silence until the gap proves real")
            return

        if target is State.PLAYING and transition.prev is State.SILENCE:
            gap = self._pending_gap
            interrupted = gap.interrupted if gap is not None else None
            if gap is not None:
                gap.interrupted = None
            result = self._tracker.advance_on_resume(now=now)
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
                if self._pending_identify is None:
                    self._schedule_identify(now)
                log.debug(
                    "Holding gap and resume until identification arbitrates (%s)",
                    result.name,
                )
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
                    self._schedule_identify(now)
                elif interrupted is not None:
                    # The spurious gap paused an identification: resume it
                    # against post-gap audio, keeping its attempt budget.
                    self._pending_identify = _PendingIdentify(
                        due=now + self._config.audio.sample_s,
                        attempts=interrupted.attempts,
                    )
                log.debug("Suppressed gap within the current track (%s)", result.name)
                return
            if result is Resume.ADVANCED:
                # The advance anchors the next track at this resume; the
                # previous track's span ends at the same boundary.
                self._finish_span(now)
                self._begin_span()
            self._flush_pending_gap(now)
            if result is Resume.REIDENTIFY:
                # Divergence or unseeded tracker: re-identify.
                self._schedule_identify(now)
            elif (
                result is Resume.ADVANCED
                and self._tracker.now_playing is not None
                and self._tracker.now_playing.track.duration_ms is None
            ):
                # Advanced into a track with no duration: nothing to track
                # locally with, so spend its one identify now; the seed adopts
                # ACR's duration and re-arms the timing model.
                self._schedule_identify(now)
            self._emit(transition, now)
            return

        if target is State.RUN_OUT_GROOVE:
            # Hold the run-out until it survives its confirmation window: a
            # last track's quiet fade can blip into run-out and right back.
            self._pending_run_out = _HeldRunOut(transition=transition, since=now)
            log.debug("Holding run-out until it persists")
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
                log.debug("Suppressed run-out blip; playback resumed")
                return
            # Leaving run-out any other way confirms it was real.
            self._flush_pending_run_out(now)

        # Any other transition means a held gap was real; emit it first.
        self._flush_pending_gap(now)
        if target is State.PLAYING:
            # Fresh needle drop / side flip: identify once music is captured.
            self._schedule_identify(now)
        else:
            # Playback context is gone; abandon any pending identification.
            # The current span too: run-out and stop anchors under-measure
            # deep fades, and a wrong trusted duration is worse than none.
            self._pending_identify = None
            self._span = None

        if target is State.IDLE:
            # Fresh session: the same record played again gets fresh
            # overrun/verify checks along with a fresh tracker.
            self._tracker.reset()
            self._overrun_checked = None
            self._verified_same = None

        self._emit(transition, now)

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

    def _poll_run_out(self, now: float) -> None:
        """Announce a held run-out once it has survived its window."""
        run_out = self._pending_run_out
        if run_out is None or now - run_out.since < _RUN_OUT_CONFIRM_S:
            return
        self._flush_pending_run_out(now)
        # Playback context is over; abandon any pending identification.
        self._pending_identify = None

    def _flush_pending_run_out(self, now: float) -> None:
        run_out = self._pending_run_out
        if run_out is None:
            return
        self._pending_run_out = None
        # The gap that led into the run-out was real; it goes first.
        self._flush_pending_gap(now)
        self._emit(run_out.transition, now)
        # The side is over; its last track gets no observed duration:
        # run-out anchors under-measure deep fades.
        self._span = None

    def _flush_pending_gap(self, now: float) -> None:
        gap = self._pending_gap
        if gap is None:
            return
        self._pending_gap = None
        self._emit(gap.transition, now)
        if gap.resume is not None:
            self._emit(gap.resume, now)

    def _resolve_held_resume(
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
            log.debug("Suppressed held gap: same track still playing")
            return False
        if context_before is not None:
            # The fingerprint just confirmed the new track: further
            # ambiguous resumes on it are same-track without asking again.
            self._verified_same = self._context_key()
        self._flush_pending_gap(now)
        return True

    def _emit(self, transition: Transition, now: float) -> None:
        # Only a playing event carries track context; every other state means
        # nothing is playing, and the last context lives in previous_event.
        if transition.next is State.PLAYING:
            event_data = self._tracker.current_snapshot(now=now)
        else:
            event_data = None
        self._events.dispatch(
            Event(
                state=transition.next,
                previous_state=transition.prev,
                occurred_at=transition.at,
                now_playing=event_data,
            )
        )

    # -- run loop -------------------------------------------------------------

    def stop(self) -> None:
        self._running = False

    def run(self, *, heartbeat: Callable[[], None] | None = None) -> None:
        cfg = self._config
        block_frames = frames_for(cfg.audio.block_ms / 1000, self._source.sample_rate)
        period = cfg.audio.block_ms / 1000.0

        self._source.start()
        self._events.start()
        self._running = True
        log.info("Record Keeper running (state=%s)", self._machine.state.value)
        last_level_log = 0.0
        deadline = time.monotonic()
        try:
            while self._running:
                now = time.monotonic()
                frame = self._source.read_latest(block_frames)
                level = band_rms_dbfs(frame, cfg.audio.sample_rate)
                if self._machine.state in _FLOOR_LEARN_STATES:
                    self._floor.update(level)
                floor = self._floor.floor_dbfs if self._floor.learned else None
                # Once a second in verbose mode, show the numbers the state
                # machine is acting on, the key data for tuning thresholds.
                if now - last_level_log >= 1.0:
                    last_level_log = now
                    log.debug(
                        "level=%.1f dBFS floor=%s state=%s",
                        level,
                        "unlearned" if floor is None else f"{floor:.1f} dBFS",
                        self._machine.state.value,
                    )
                transition = self._machine.step(
                    level,
                    floor,
                    now,
                    at_end_of_side=self._tracker.at_end_of_side(now=now),
                    near_track_end=self._tracker.near_track_end(now=now),
                )
                if transition is not None:
                    self._handle(transition, now)
                self._poll_identify(now)
                self._poll_new_releases(now)
                self._check_overrun(now)
                self._poll_run_out(now)
                if heartbeat is not None:
                    # Reached only by a loop that measured a frame and acted on
                    # it, which is what the service manager is watching for.
                    heartbeat()
                # A device that stopped delivering leaves the ring holding its
                # last audio forever, which reads as a record frozen mid-state.
                # Nothing in-process can revive it, so fail loudly and let the
                # service manager restart with a fresh stream.
                if self._source.stalled:
                    raise AudioStalled("no audio from the capture device")
                # Stop cleanly when a finite file source is exhausted.
                if self._source.finished:
                    log.info("Source exhausted; stopping")
                    break
                # Sleep to the next frame's deadline rather than for a whole
                # period: sleeping a full period *after* the work means every
                # frame costs a period plus however long the frame took, so
                # the loop always runs slower than the audio it is measuring.
                deadline += period
                behind = time.monotonic() - deadline
                if behind > period:
                    # A blocking identify, or a busy Pi, put us well behind.
                    # Catching up would only re-read audio already analyzed,
                    # so pick the cadence up again from here.
                    deadline = time.monotonic()
                elif behind < 0:
                    time.sleep(-behind)
        finally:
            self._running = False
            self._source.stop()
            self._events.stop()
