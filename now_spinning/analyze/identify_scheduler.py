from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial

from .. import journal
from ..audio.clips import Clip, UnmixedClip, build_clip
from ..audio.failed_clips import FailedClips
from ..collection.collection import Readings
from ..collection.release import TrackRef
from ..config import AudioConfig, IdentifyConfig
from ..generation import SessionGeneration
from ..identify.identification import (
    ClipUnusable,
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Refused,
    Unreachable,
    Unrecognized,
)
from ..journal import entries
from ..offload import Answered, Dropped, Failed, Offloaded, Stale
from ..thread import to_thread
from .playhead import PlayheadAsk
from .resolve import Resolution, Resolver


@dataclass(frozen=True)
class PendingIdentify:
    due: float
    attempts: int = 0
    clip_from: float | None = None
    """The earliest the clip may begin, on the time base, where the music before
    it belongs to another track."""
    late: bool = False
    """The track was already given up on."""


class ScheduleReason(StrEnum):
    NEEDLE_DOWN = "needle_down"
    GAP = "gap"
    OVERRUN = "overrun"
    RUN_OUT = "run_out"
    PLAYBACK_ENDED = "playback_ended"
    SHUTDOWN = "shutdown"
    RESUMED = "resumed"
    REFUSED = "refused"
    NEXT_ATTEMPT = "next_attempt"
    LATE_ATTEMPT = "late_attempt"


@dataclass(frozen=True)
class Identified:
    identification: Identification
    readings: Readings | None
    identifications: tuple[Identification, ...]
    captured_at: float
    clip_s: float
    stretch: float = 1.0
    """The clip's, whose answer's times are already converted to the audio as
    played."""

    def measured_at(self) -> float:
        """When ``identification.play_offset_ms`` was measured, on the time base."""
        return self.identification.measured_at(self.captured_at, self.clip_s)


@dataclass(frozen=True)
class Unidentified:
    outcome: Unrecognized | ClipUnusable | Refused | Unreachable
    attempt: int


IdentifyAnswer = Identified | Unidentified


@dataclass
class _InFlight:
    offloaded: Offloaded[tuple[IdentifyOutcome, Resolution | None]]
    attempt: int
    captured_at: float
    clip_s: float
    stretch: float
    unmixed_clip: UnmixedClip


@dataclass(frozen=True)
class _Judged:
    """A clip the identifier judged, which nothing has been accepted from yet."""

    unmixed_clip: UnmixedClip
    attempt: int


@dataclass(frozen=True)
class GaveUp: ...


@dataclass(frozen=True)
class NextAttempt:
    attempts: int


Rejection = NextAttempt | GaveUp

_TASK_BACKSTOP_S = 120.0
"""Not the request's deadline: the identifier bounds its own call. This bounds the whole
task, so it catches the find in the collection behind the call, which runs on a thread
and cannot be interrupted, and nothing else would ever clear the flight."""


# A platter or a pressing can play a fraction of a percent off the identifier's
# copy, enough that every clip of a record fails at one speed and matches at
# another, in either direction. The attempts take turns at the clip as played,
# then at each of these.
STRETCHED = (1.005, 0.995)


class IdentifyScheduler:
    def __init__(
        self,
        audio_config: AudioConfig,
        identify_config: IdentifyConfig,
        identifier: Identifier,
        *,
        read_clip: Callable[[float], UnmixedClip],
        resolve: Resolver,
        session_generation: SessionGeneration,
        failed_clips: FailedClips | None = None,
        backstop_s: float = _TASK_BACKSTOP_S,
        stretched: tuple[float, ...] = STRETCHED,
    ):
        self._audio_config = audio_config
        self._identify_config = identify_config
        self._identifier = identifier
        self._read_clip = read_clip
        self._resolve = resolve
        self._session_generation = session_generation
        self._backstop_s = backstop_s
        self._pending_identify: PendingIdentify | None = None
        self._interrupted_identify: PendingIdentify | None = None
        self._in_flight: _InFlight | None = None
        self._submissions = 0
        self._failed_clips = failed_clips
        self._judged: _Judged | None = None
        self._stretches = (1.0, *stretched)
        self._stretch_order = self._stretches

    @property
    def pending_identify(self) -> PendingIdentify | None:
        return self._pending_identify

    @property
    def idle(self) -> bool:
        """No identification is scheduled or awaiting another attempt."""
        return self._pending_identify is None

    @property
    def submissions(self) -> int:
        """How many calls went out, ever. A caller compares the count at two
        moments."""
        return self._submissions

    def schedule(
        self,
        now: float,
        reason: ScheduleReason | PlayheadAsk,
        *,
        delay: float | None = None,
        clip_from: float | None = None,
    ) -> None:
        if delay is None:
            delay = self._audio_config.min_clip_s
        journal.write(entries.IdentifyScheduled(reason=reason, delay_s=delay))
        self._pending_identify = PendingIdentify(due=now + delay, clip_from=clip_from)
        self._interrupted_identify = None

    def interrupt(self, reason: ScheduleReason) -> None:
        """Stops asking until the interrupted identification is resumed or
        discarded."""
        self._cancel(reason)
        pending_identify, self._pending_identify = self._pending_identify, None
        # A late attempt is of a track already given up on, so the music after
        # the interruption gets attempts of its own.
        self._interrupted_identify = (
            None
            if pending_identify is not None and pending_identify.late
            else pending_identify
        )

    def discard_interrupted(self) -> None:
        self._interrupted_identify = None

    def abandon(self, reason: ScheduleReason) -> None:
        """Also forgets the stretch of the last accepted answer, because the
        next playback may be a record that needs none."""
        self._cancel(reason)
        self._pending_identify = None
        self._interrupted_identify = None
        self._stretch_order = self._stretches

    async def aclose(self) -> None:
        in_flight = self._in_flight
        self._cancel(ScheduleReason.SHUTDOWN)
        self._pending_identify = None
        if in_flight is not None:
            await in_flight.offloaded.wait()
        if self._failed_clips is not None:
            await self._failed_clips.aclose()

    def _cancel(self, reason: ScheduleReason) -> None:
        in_flight = self._in_flight
        if in_flight is None:
            return
        self._in_flight = None
        in_flight.offloaded.cancel()
        journal.write(entries.OffloadStale(task="identify", reason=reason))
        self._count_attempt(in_flight)

    def ask_again(
        self, now: float, ask: PlayheadAsk, *, tracking: bool
    ) -> GaveUp | None:
        """Schedules ``ask``, and answers ``GaveUp`` where an interrupted
        identification had no attempts left.

        The attempts an interrupted identification spent still count, or a
        track flapping in and out of quiet would ask without bound. One
        already scheduled keeps its schedule.
        """
        if self._interrupted_identify is not None:
            return self._resume(now, self._interrupted_identify, ask, tracking=tracking)
        if self.idle:
            self.schedule(now, ask)
        return None

    def resume_interrupted(self, now: float, *, tracking: bool) -> GaveUp | None:
        """Schedules again on the attempts an interrupted identification had
        left, and answers ``GaveUp`` where it had none."""
        if self._interrupted_identify is None:
            return None
        return self._resume(
            now,
            self._interrupted_identify,
            ScheduleReason.RESUMED,
            tracking=tracking,
        )

    def _resume(
        self,
        now: float,
        interrupted_identify: PendingIdentify,
        reason: ScheduleReason | PlayheadAsk,
        *,
        tracking: bool,
    ) -> GaveUp | None:
        self._interrupted_identify = None
        attempts = interrupted_identify.attempts
        if attempts >= self._identify_config.max_attempts:
            return self._give_up(now, attempts, tracking=tracking)
        journal.write(
            entries.IdentifyScheduled(
                reason=reason, delay_s=self._audio_config.min_clip_s
            )
        )
        self._pending_identify = PendingIdentify(
            due=now + self._audio_config.min_clip_s, attempts=attempts
        )
        return None

    def poll(
        self,
        now: float,
        *,
        music_since: float | None,
        preferred_track_ref: TrackRef | None,
    ) -> None:
        """``music_since`` is where the music now playing began, or None while
        nothing plays. A call waits for ``min_clip_s`` of that music."""
        pending_identify = self._pending_identify
        if (
            pending_identify is None
            or self._in_flight is not None
            or music_since is None
        ):
            return
        if pending_identify.clip_from is not None:
            music_since = max(music_since, pending_identify.clip_from)
        if now < max(pending_identify.due, music_since + self._audio_config.min_clip_s):
            return
        self.submit(
            now,
            music_since=music_since,
            preferred_track_ref=preferred_track_ref,
            attempt=pending_identify.attempts,
        )

    def submit(
        self,
        now: float,
        *,
        music_since: float,
        preferred_track_ref: TrackRef | None,
        attempt: int = 0,
    ) -> None:
        # Before the music began is the needle drop or the silence of a gap.
        seconds = min(self._audio_config.max_clip_s, now - music_since)
        # Read here because the ring moves on, and built in the task because the
        # resampling outlasts a block.
        unmixed_clip = self._read_clip(seconds)
        stretch = self._stretch_order[attempt % len(self._stretch_order)]
        self._submissions += 1
        self._in_flight = _InFlight(
            offloaded=Offloaded(
                asyncio.create_task(
                    self._ask(
                        unmixed_clip,
                        preferred_track_ref,
                        attempt=attempt,
                        captured_at=now,
                        clip_s=seconds,
                        stretch=stretch,
                    ),
                    name="identify",
                ),
                label="identify",
                session_generation=self._session_generation,
            ),
            attempt=attempt,
            captured_at=now,
            clip_s=seconds,
            stretch=stretch,
            unmixed_clip=unmixed_clip,
        )

    async def _ask(
        self,
        unmixed_clip: UnmixedClip,
        preferred_track_ref: TrackRef | None,
        *,
        attempt: int,
        captured_at: float,
        clip_s: float,
        stretch: float,
    ) -> tuple[IdentifyOutcome, Resolution | None]:
        return await asyncio.wait_for(
            self._build_and_identify(
                unmixed_clip,
                preferred_track_ref,
                attempt=attempt,
                captured_at=captured_at,
                clip_s=clip_s,
                stretch=stretch,
            ),
            self._backstop_s,
        )

    async def _build_and_identify(
        self,
        unmixed_clip: UnmixedClip,
        preferred_track_ref: TrackRef | None,
        *,
        attempt: int,
        captured_at: float,
        clip_s: float,
        stretch: float,
    ) -> tuple[IdentifyOutcome, Resolution | None]:
        clip = await to_thread(partial(build_clip, stretch=stretch), unmixed_clip)
        self._journal_request(
            clip,
            attempt=attempt,
            captured_at=captured_at,
            clip_s=clip_s,
            stretch=stretch,
        )
        return await self._identify_and_resolve(clip.wav, preferred_track_ref)

    def _journal_request(
        self,
        clip: Clip,
        *,
        attempt: int,
        captured_at: float,
        clip_s: float,
        stretch: float,
    ) -> None:
        measurement = clip.measurement
        journal.write(
            entries.IdentifyRequest(
                attempt=attempt + 1,
                seconds=clip_s,
                clip_start_t=journal.elapsed(captured_at - clip_s),
                clip_end_t=journal.elapsed(captured_at),
                bytes=len(clip.wav),
                rate=measurement.rate,
                samples=measurement.samples,
                channel_imbalance_db=measurement.channel_imbalance_db,
                rms_dbfs=measurement.rms_dbfs,
                peak_dbfs=measurement.peak_dbfs,
                clamped=measurement.clamped,
                antialias_loss_db=measurement.antialias_loss_db,
                above_cutoff_db=measurement.above_cutoff_db,
                late=attempt >= self._identify_config.max_attempts or None,
                stretch=None if stretch == 1.0 else stretch,
            )
        )

    async def _identify_and_resolve(
        self, wav: bytes, preferred_track_ref: TrackRef | None
    ) -> tuple[IdentifyOutcome, Resolution | None]:
        outcome = await self._identifier.identify(wav)
        if isinstance(outcome, Recognized):
            return outcome, await self._resolve(
                outcome.identifications, preferred_track_ref
            )
        return outcome, None

    async def wait_for_answer(self) -> None:
        in_flight = self._in_flight
        if in_flight is not None:
            await in_flight.offloaded.wait()

    def take(self) -> IdentifyAnswer | None:
        in_flight = self._in_flight
        if in_flight is None or not in_flight.offloaded.done:
            return None
        self._in_flight = None
        match in_flight.offloaded.take():
            case Answered(value=(outcome, resolution)):
                pass
            case Stale():
                self._count_attempt(in_flight)
                return None
            case Dropped():
                return None
            case Failed(error=error):
                outcome, resolution = _unreachable(error, self._backstop_s), None
        # A call refused or unreachable shows nothing about its clip.
        self._judged = (
            None
            if isinstance(outcome, (Refused, Unreachable))
            or _unowned(outcome, resolution, self._identify_config.min_confidence)
            else _Judged(in_flight.unmixed_clip, in_flight.attempt)
        )
        return _answer(in_flight, outcome, resolution)

    def _count_attempt(self, in_flight: _InFlight) -> None:
        if self._pending_identify is not None:
            self._pending_identify = replace(
                self._pending_identify, attempts=in_flight.attempt + 1
            )

    def accepted(self, answer: Identified) -> None:
        """Stops asking, and tries the answer's stretch first from here on."""
        self._stretch_order = (answer.stretch,) + tuple(
            stretch for stretch in self._stretches if stretch != answer.stretch
        )
        self.stop_asking()

    def stop_asking(self) -> None:
        self._pending_identify = None
        self._judged = None

    def refused(self, now: float, refused: Refused) -> bool:
        """Waits out what the service asked for, spending no attempt. True
        where an identification is still pending."""
        pending_identify = self._pending_identify
        if pending_identify is None:
            return False
        self._pending_identify = replace(
            pending_identify, due=now + refused.retry_after_s
        )
        journal.write(
            entries.IdentifyScheduled(
                reason=ScheduleReason.REFUSED, delay_s=refused.retry_after_s
            )
        )
        return True

    def rejected(self, now: float, *, tracking: bool) -> Rejection | None:
        """None where nothing is pending, and for a late attempt, whose track was
        already given up on. ``tracking`` is whether a track is tracked, which
        late attempts would add nothing to."""
        self._save_judged()
        pending_identify = self._pending_identify
        if pending_identify is None:
            return None
        attempts = pending_identify.attempts + 1
        if pending_identify.late:
            self._schedule_late(now, attempts)
            return None
        if attempts >= self._identify_config.max_attempts:
            return self._give_up(now, attempts, tracking=tracking)
        due = now + min(
            self._audio_config.min_clip_s * (1 + _ATTEMPT_SPACING_GROWTH * attempts),
            _MAX_ATTEMPT_SPACING_S,
        )
        self._pending_identify = replace(pending_identify, attempts=attempts, due=due)
        journal.write(
            entries.IdentifyScheduled(
                reason=ScheduleReason.NEXT_ATTEMPT, delay_s=due - now
            )
        )
        return NextAttempt(attempts=attempts)

    def _save_judged(self) -> None:
        judged, self._judged = self._judged, None
        if judged is None or self._failed_clips is None:
            return
        self._failed_clips.keep(judged.unmixed_clip, judged.attempt + 1)

    def _give_up(self, now: float, attempts: int, *, tracking: bool) -> GaveUp:
        journal.write(entries.IdentifyGaveUp(attempts=attempts))
        if tracking:
            self._pending_identify = None
        else:
            self._schedule_late(now, attempts)
        return GaveUp()

    def _schedule_late(self, now: float, attempts: int) -> None:
        if attempts >= self._identify_config.max_attempts + _LATE_ATTEMPTS:
            self._pending_identify = None
            return
        journal.write(
            entries.IdentifyScheduled(
                reason=ScheduleReason.LATE_ATTEMPT, delay_s=_LATE_ATTEMPT_SPACING_S
            )
        )
        self._pending_identify = PendingIdentify(
            due=now + _LATE_ATTEMPT_SPACING_S, attempts=attempts, late=True
        )


def _unowned(
    outcome: IdentifyOutcome, resolution: Resolution | None, min_confidence: float
) -> bool:
    """A confident answer found on no release: the clip identified."""
    return (
        isinstance(outcome, Recognized)
        and resolution is None
        and (outcome.best.confidence or 0) >= min_confidence
    )


def _unreachable(error: BaseException, waited_s: float) -> Unreachable:
    if isinstance(error, TimeoutError):
        journal.write(entries.OffloadTimedOut(task="identify", waited_s=waited_s))
    else:
        journal.write(entries.OffloadFailed.of(error, task="identify"))
    return Unreachable()


def _answer(
    in_flight: _InFlight, outcome: IdentifyOutcome, resolution: Resolution | None
) -> IdentifyAnswer:
    if not isinstance(outcome, Recognized):
        return Unidentified(outcome=outcome, attempt=in_flight.attempt)
    stretch = in_flight.stretch
    return Identified(
        identification=(
            outcome.best if resolution is None else resolution.identification
        ).as_played(stretch),
        readings=None if resolution is None else resolution.readings,
        identifications=tuple(
            identification.as_played(stretch)
            for identification in outcome.identifications
        ),
        captured_at=in_flight.captured_at,
        clip_s=in_flight.clip_s,
        stretch=in_flight.stretch,
    )


# Each attempt waits this much longer than the last, as a fraction of min_clip_s,
# so later clips drift past an intro that failed to fingerprint. The cap
# keeps a long run of attempts clipping the track at a steady spacing.
_ATTEMPT_SPACING_GROWTH = 0.5
_MAX_ATTEMPT_SPACING_S = 45.0


# Spread over the rest of a long track, whose later minutes may fingerprint where
# the first three did not.
_LATE_ATTEMPTS = 3
_LATE_ATTEMPT_SPACING_S = 75.0
