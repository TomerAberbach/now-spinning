from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.analyze.identify_scheduler import (
    GaveUp,
    Identified,
    IdentifyScheduler,
    NextAttempt,
    PendingIdentify,
    Rejection,
    ScheduleReason,
    Unidentified,
)
from now_spinning.analyze.playhead import PlayheadAsk
from now_spinning.analyze.resolve import Resolution, Resolver
from now_spinning.audio.clips import UnmixedClip
from now_spinning.audio.failed_clips import FailedClips
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.release import Release, Track, TrackRef
from now_spinning.config import AudioConfig, ClipsConfig, Config, IdentifyConfig
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Unreachable,
    Unrecognized,
)
from now_spinning.journal.reader import of_kind
from tests.fakes import unmixed_clip


async def test_an_answer_carries_the_moment_its_clip_was_taken() -> None:
    scheduler = build_scheduler()
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = recognized(scheduler)
    assert answer.captured_at == 100.0
    assert answer.identification is IDENTIFICATION


async def test_the_anchor_backs_off_the_clip_the_identifier_left_unmatched() -> None:
    matched_to_ms = 9_500
    scheduler = build_scheduler(
        _Identifier(replace(IDENTIFICATION, clip_end_ms=matched_to_ms))
    )
    scheduler.submit(100.0, music_since=88.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = recognized(scheduler)
    assert answer.clip_s == 12.0
    assert answer.measured_at() == 97.5


async def test_the_clip_ends_the_anchor_when_the_matched_region_is_unknown() -> None:
    scheduler = build_scheduler(_Identifier(replace(IDENTIFICATION, clip_end_ms=None)))
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = recognized(scheduler)
    assert answer.measured_at() == 100.0


async def test_a_clip_over_the_whole_ring_anchors_where_the_match_ended() -> None:
    matched_to_ms = 9_500
    scheduler = build_scheduler(
        _Identifier(replace(IDENTIFICATION, clip_end_ms=matched_to_ms))
    )
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = recognized(scheduler)
    assert answer.clip_s == Config().audio.max_clip_s
    assert answer.measured_at() == 100.0 - (20.0 - 9.5)


async def test_a_stretched_answer_times_the_track_in_the_audio_as_played() -> None:
    stretch = 1.005
    scheduler = build_scheduler(
        _Identifier(
            replace(
                IDENTIFICATION,
                play_offset_ms=round(60_000 * stretch),
                clip_end_ms=round(9_000 * stretch),
            )
        )
    )

    answer = await _answer_of(scheduler, attempt=1)

    assert answer.stretch == stretch
    assert answer.identification.play_offset_ms == 60_000
    assert answer.measured_at() == pytest.approx(100.0 - (12.0 - 9.0))


@pytest.mark.parametrize(
    ("attempt", "expected_stretch"), [(0, 1.0), (1, 1.005), (2, 0.995), (3, 1.0)]
)
async def test_attempts_take_turns_at_the_speed_their_clip_is_sent_at(
    attempt: int, expected_stretch: float
) -> None:
    scheduler = build_scheduler()

    answer = await _answer_of(scheduler, attempt)

    assert answer.stretch == expected_stretch


@pytest.mark.parametrize(
    ("attempt", "expected_stretch"), [(0, 1.005), (1, 1.005), (2, 1.0), (3, 0.995)]
)
async def test_the_stretch_of_an_accepted_answer_is_tried_twice_before_the_others(
    attempt: int, expected_stretch: float
) -> None:
    scheduler = build_scheduler()
    scheduler.accepted(await _answer_of(scheduler, attempt=1))

    answer = await _answer_of(scheduler, attempt)

    assert answer.stretch == expected_stretch


@pytest.mark.parametrize(
    ("attempt", "expected_stretch"), [(0, 1.005), (1, 1.0), (2, 0.995)]
)
async def test_the_next_playback_tries_the_stretch_of_an_accepted_answer_once_first(
    attempt: int, expected_stretch: float
) -> None:
    scheduler = build_scheduler()
    scheduler.accepted(await _answer_of(scheduler, attempt=1))

    scheduler.abandon(ScheduleReason.PLAYBACK_ENDED)

    assert (await _answer_of(scheduler, attempt)).stretch == expected_stretch


async def test_the_stretch_of_an_unaccepted_answer_is_not_tried_first() -> None:
    scheduler = build_scheduler(reading=READING)
    await _answer_of(scheduler, attempt=1)

    assert (await _answer_of(scheduler, attempt=0)).stretch == 1.0


async def _answer_of(scheduler: IdentifyScheduler, attempt: int) -> Identified:
    scheduler.submit(100.0, music_since=88.0, preferred_track_ref=None, attempt=attempt)
    await settle(scheduler)
    return recognized(scheduler)


def recognized(scheduler: IdentifyScheduler) -> Identified:
    answer = scheduler.take()
    assert isinstance(answer, Identified)
    return answer


async def test_an_answer_from_a_replaced_belief_is_stale() -> None:
    session_generation = SessionGeneration()
    scheduler = build_scheduler(session_generation=session_generation)
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    session_generation.bump()

    assert scheduler.take() is None


async def test_an_answer_about_a_replaced_belief_still_costs_its_call() -> None:
    session_generation = SessionGeneration()
    scheduler = build_scheduler(session_generation=session_generation)
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.submit(12.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    session_generation.bump()
    assert scheduler.take() is None

    assert scheduled(scheduler).attempts == 1


async def test_a_call_that_raised_is_an_answer_rather_than_a_crash() -> None:
    class _Exploding(_Identifier):
        async def identify(self, wav: bytes, /) -> IdentifyOutcome:
            raise RuntimeError("boom")

    scheduler = build_scheduler(_Exploding())
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.submit(12.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = scheduler.take()

    assert isinstance(answer, Unidentified)
    assert isinstance(answer.outcome, Unreachable)


async def test_the_clip_is_read_at_the_moment_of_the_request() -> None:
    read: list[float] = []
    scheduler = build_scheduler(on_read=read.append)

    scheduler.submit(100.0, music_since=85.0, preferred_track_ref=None)

    assert read == [15.0]
    await settle(scheduler)


async def test_a_failed_attempt_saves_its_clip(
    tmp_path: Path, journal_file: Path
) -> None:
    failed_clips = FailedClips(ClipsConfig(dir=tmp_path / "clips"))
    scheduler = build_scheduler(_Identifier(None), failed_clips=failed_clips)

    await _reject(scheduler)

    (saved_path,) = (tmp_path / "clips").iterdir()
    journal.close()
    (saved,) = of_kind(journal_file, "identify.clip_saved")
    assert saved["path"] == saved_path.name


async def test_an_unreachable_identifier_saves_no_clip(tmp_path: Path) -> None:
    class _Exploding(_Identifier):
        async def identify(self, wav: bytes, /) -> IdentifyOutcome:
            raise RuntimeError("boom")

    failed_clips = FailedClips(ClipsConfig(dir=tmp_path / "clips"))
    scheduler = build_scheduler(_Exploding(), failed_clips=failed_clips)

    await _reject(scheduler)

    assert not (tmp_path / "clips").exists()


async def test_a_clip_that_cannot_be_saved_is_journaled(
    tmp_path: Path, journal_file: Path
) -> None:
    (tmp_path / "clips").write_text("a file where the directory goes")
    failed_clips = FailedClips(ClipsConfig(dir=tmp_path / "clips"))
    scheduler = build_scheduler(_Identifier(None), failed_clips=failed_clips)

    await _reject(scheduler)

    assert _failures(journal_file) == ["identify.save_clip"]


async def _reject(scheduler: IdentifyScheduler) -> None:
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.submit(12.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)
    scheduler.take()
    scheduler.rejected(13.0, tracking=False)
    await scheduler.aclose()


async def test_nothing_comes_back_before_the_call_does() -> None:
    scheduler = build_scheduler()
    scheduler.submit(0.0, music_since=0.0, preferred_track_ref=None)

    assert scheduler.take() is None
    await settle(scheduler)
    assert scheduler.take() is not None


async def test_a_rejected_answer_keeps_the_attempts_moving() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    rejection = scheduler.rejected(now=20.0, tracking=True)

    assert rejection == NextAttempt(attempts=1)
    assert scheduled(scheduler).due > 20.0


@pytest.mark.parametrize(
    ("growth_s", "expected_wait_s"),
    [(0.0, 12.0), (6.0, 18.0), (40.0, 45.0)],
    ids=["flat", "growing", "capped"],
)
async def test_the_next_attempt_waits_min_clip_plus_the_growth_up_to_the_cap(
    growth_s: float, expected_wait_s: float
) -> None:
    identify_config = IdentifyConfig(attempt_interval_growth_s=growth_s)
    scheduler = build_scheduler(identify_config=identify_config)
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    scheduler.rejected(now=20.0, tracking=True)

    assert scheduled(scheduler).due == 20.0 + expected_wait_s


async def test_the_next_attempt_waits_for_a_whole_clip_past_the_cap() -> None:
    audio_config = AudioConfig(min_clip_s=60.0, max_clip_s=70.0)
    scheduler = build_scheduler(audio_config=audio_config)
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    scheduler.rejected(now=100.0, tracking=True)

    assert scheduled(scheduler).due == 100.0 + 60.0


async def test_using_every_attempt_gives_up() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    spent = Config().identify.max_attempts
    for _ in range(spent - 1):
        scheduler.rejected(now=20.0, tracking=True)

    assert scheduler.rejected(now=20.0, tracking=True) == GaveUp()
    assert scheduler.pending_identify is None


async def test_an_untracked_track_given_up_on_is_asked_about_late() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    assert _give_up_untracked(scheduler) == GaveUp()

    assert scheduled(scheduler).due == 100.0 + 75.0


async def test_late_attempts_run_out_without_giving_up_again() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    _give_up_untracked(scheduler)

    rejections = [
        scheduler.rejected(now, tracking=False) for now in (175.0, 250.0, 325.0)
    ]

    assert rejections == [None, None, None]
    assert scheduler.idle


async def test_a_late_attempt_interrupted_leaves_the_next_track_every_attempt() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    _give_up_untracked(scheduler)
    scheduler.interrupt(ScheduleReason.GAP)

    scheduler.ask_again(200.0, PlayheadAsk.ARBITRATE, tracking=False)

    assert scheduled(scheduler).attempts == 0


def _give_up_untracked(scheduler: IdentifyScheduler) -> Rejection | None:
    for _ in range(Config().identify.max_attempts - 1):
        scheduler.rejected(100.0, tracking=False)
    return scheduler.rejected(100.0, tracking=False)


async def test_a_rejection_with_nothing_waiting_says_so() -> None:
    scheduler = build_scheduler()

    assert scheduler.rejected(now=20.0, tracking=True) is None


async def test_an_interrupted_identification_resumes_on_what_is_left() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.rejected(now=10.0, tracking=True)

    scheduler.interrupt(ScheduleReason.GAP)
    assert scheduler.pending_identify is None

    scheduler.resume_interrupted(50.0, tracking=True)
    assert scheduled(scheduler).attempts == 1
    assert scheduled(scheduler).due == 50.0 + Config().audio.min_clip_s


async def test_asking_again_while_idle_schedules() -> None:
    scheduler = build_scheduler()
    assert scheduler.idle

    scheduler.ask_again(10.0, PlayheadAsk.VERIFY, tracking=True)

    assert not scheduler.idle
    assert scheduled(scheduler).due == 10.0 + Config().audio.min_clip_s


async def test_an_identification_already_scheduled_keeps_its_schedule() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.rejected(now=10.0, tracking=True)
    before = scheduled(scheduler)

    scheduler.ask_again(50.0, PlayheadAsk.VERIFY, tracking=True)

    assert scheduled(scheduler) == before


async def test_an_identification_stopped_leaves_the_scheduler_idle() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    scheduler.stop_asking()

    assert scheduler.idle


def scheduled(scheduler: IdentifyScheduler) -> PendingIdentify:
    assert scheduler.pending_identify is not None
    return scheduler.pending_identify


async def test_an_interrupted_call_counts_its_attempt() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.submit(12.0, music_since=0.0, preferred_track_ref=None)

    scheduler.interrupt(ScheduleReason.GAP)

    scheduler.resume_interrupted(15.0, tracking=True)
    assert scheduled(scheduler).attempts == 1


async def test_asking_after_an_interrupt_asks_on_the_attempts_left() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.rejected(now=10.0, tracking=True)
    scheduler.interrupt(ScheduleReason.GAP)

    scheduler.ask_again(50.0, PlayheadAsk.VERIFY, tracking=True)

    assert scheduled(scheduler).attempts == 1


async def test_resuming_with_no_attempts_left_gives_up() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    for _ in range(Config().identify.max_attempts - 1):
        scheduler.rejected(now=10.0, tracking=True)
    scheduler.submit(
        12.0,
        music_since=0.0,
        preferred_track_ref=None,
        attempt=scheduled(scheduler).attempts,
    )
    scheduler.interrupt(ScheduleReason.GAP)

    assert scheduler.resume_interrupted(50.0, tracking=True) == GaveUp()
    assert scheduler.idle


async def test_resuming_untracked_with_no_attempts_left_is_asked_about_late() -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    for _ in range(Config().identify.max_attempts - 1):
        scheduler.rejected(10.0, tracking=False)
    scheduler.submit(
        12.0,
        music_since=0.0,
        preferred_track_ref=None,
        attempt=scheduled(scheduler).attempts,
    )
    scheduler.interrupt(ScheduleReason.GAP)

    assert scheduler.resume_interrupted(50.0, tracking=False) == GaveUp()

    assert scheduled(scheduler).due == 50.0 + 75.0


def _schedule(scheduler: IdentifyScheduler) -> None:
    scheduler.schedule(20.0, ScheduleReason.OVERRUN)


def _abandon(scheduler: IdentifyScheduler) -> None:
    scheduler.abandon(ScheduleReason.RUN_OUT)


def _discard(scheduler: IdentifyScheduler) -> None:
    scheduler.discard_interrupted()


def _interrupt_again(scheduler: IdentifyScheduler) -> None:
    scheduler.interrupt(ScheduleReason.GAP)


@pytest.mark.parametrize("discard", [_schedule, _abandon, _discard, _interrupt_again])
async def test_an_interrupted_identification_discarded_is_not_resumed(
    discard: Callable[[IdentifyScheduler], None],
) -> None:
    scheduler = build_scheduler()
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    scheduler.interrupt(ScheduleReason.GAP)

    discard(scheduler)
    scheduler.stop_asking()
    scheduler.resume_interrupted(50.0, tracking=True)

    assert scheduler.idle


async def test_a_find_that_never_returns_is_bounded_like_the_call() -> None:
    async def resolve_forever(
        identifications: Sequence[Identification], preferred_track_ref: TrackRef | None
    ) -> Resolution | None:
        await asyncio.Event().wait()
        return None

    scheduler = build_scheduler(resolve=resolve_forever, backstop_s=0.01)
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)

    answer = scheduler.take()

    assert isinstance(answer, Unidentified)
    assert isinstance(answer.outcome, Unreachable)


async def test_a_stale_answer_that_raised_is_journaled(journal_file: Path) -> None:
    class _Exploding(_Identifier):
        async def identify(self, wav: bytes, /) -> IdentifyOutcome:
            raise RuntimeError("boom")

    session_generation = SessionGeneration()
    scheduler = build_scheduler(_Exploding(), session_generation=session_generation)
    scheduler.submit(100.0, music_since=0.0, preferred_track_ref=None)
    await settle(scheduler)
    session_generation.bump()

    assert scheduler.take() is None

    assert _failures(journal_file) == ["identify"]


IDENTIFICATION = Identification(
    title="One",
    artist="Artist",
    release_title="Title",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=4_000,
    confidence=90,
)


RELEASE = Release(
    discogs_id=1,
    title="Title",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=200_000),),
)
READING = Reading(
    release=RELEASE,
    track=RELEASE.tracks[0],
    title_similarity=1.0,
    artist_similarity=1.0,
)


class _Identifier(Identifier):
    def __init__(self, identification: Identification | None = IDENTIFICATION):
        self._identification = identification
        self.calls = 0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        if self._identification is None:
            return Unrecognized()
        return Recognized((self._identification,))


def build_scheduler(
    identifier: _Identifier | None = None,
    *,
    reading: Reading | None = None,
    session_generation: SessionGeneration | None = None,
    resolve: Resolver | None = None,
    backstop_s: float = 120.0,
    on_read: Callable[[float], None] | None = None,
    failed_clips: FailedClips | None = None,
    identify_config: IdentifyConfig | None = None,
    audio_config: AudioConfig | None = None,
) -> IdentifyScheduler:
    async def resolve_to_reading(
        identifications: Sequence[Identification], preferred_track_ref: TrackRef | None
    ) -> Resolution | None:
        if reading is None:
            return None
        return Resolution(identification=identifications[0], readings=Readings(reading))

    def read_clip(seconds: float) -> UnmixedClip:
        if on_read is not None:
            on_read(seconds)
        return unmixed_clip()

    config = Config()
    return IdentifyScheduler(
        audio_config or config.audio,
        identify_config or config.identify,
        identifier or _Identifier(),
        read_clip=read_clip,
        resolve=resolve or resolve_to_reading,
        session_generation=session_generation or SessionGeneration(),
        failed_clips=failed_clips,
        backstop_s=backstop_s,
    )


async def settle(scheduler: IdentifyScheduler) -> None:
    await scheduler.wait_for_answer()


def _failures(journal_file: Path) -> list[str]:
    journal.close()
    return [entry["task"] for entry in of_kind(journal_file, "offload.failed")]
