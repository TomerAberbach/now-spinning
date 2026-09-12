from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from now_spinning.analyze.identify_scheduler import (
    GaveUp,
    Identified,
    IdentifyScheduler,
    PendingIdentify,
    Retrying,
    Unidentified,
)
from now_spinning.analyze.resolve import Resolution
from now_spinning.audio.clips import Clip
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Unreachable,
    Unrecognized,
)
from tests.fakes import clip_of

IDENT = Identification(
    title="One",
    artist="Artist",
    album="AlbumSession",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=4_000,
    confidence=90,
)


class _Identifier(Identifier):
    def __init__(self, ident: Identification | None = IDENT):
        self._ident = ident
        self.calls = 0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        return Unrecognized() if self._ident is None else Recognized((self._ident,))

    async def aclose(self) -> None:
        pass


def scheduler(
    identifier: _Identifier | None = None,
    *,
    match: Reading | None = None,
    generation: SessionGeneration | None = None,
) -> IdentifyScheduler:
    async def resolve(
        idents: Sequence[Identification], prefer: TrackRef | None
    ) -> Resolution | None:
        if match is None:
            return None
        return Resolution(identification=idents[0], readings=Readings(match))

    def clip(seconds: float) -> Clip:
        return clip_of()

    config = Config()
    return IdentifyScheduler(
        config.audio,
        config.identify,
        identifier or _Identifier(),
        clip=clip,
        resolve=resolve,
        generation=generation or SessionGeneration(),
    )


def recognized(sched: IdentifyScheduler) -> Identified:
    answer = sched.take()
    assert isinstance(answer, Identified)
    return answer


def scheduled(sched: IdentifyScheduler) -> PendingIdentify:
    assert sched.pending is not None
    return sched.pending


async def settle(sched: IdentifyScheduler) -> None:
    await sched.wait_for_answer()


async def test_an_answer_carries_the_moment_its_clip_was_taken() -> None:
    sched = scheduler()
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = recognized(sched)
    assert answer.captured_at == 100.0
    assert answer.ident is IDENT


async def test_the_anchor_backs_off_the_clip_the_identifier_left_unmatched() -> None:
    matched_to_ms = 9_500
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=matched_to_ms)))
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = recognized(sched)
    assert answer.clip_s == 12.0
    assert answer.measured_at() == 97.5


async def test_the_clip_ends_the_anchor_when_the_matched_region_is_unknown() -> None:
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=None)))
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = recognized(sched)
    assert answer.measured_at() == 100.0


async def test_a_retry_over_the_whole_ring_anchors_where_the_match_ended() -> None:
    matched_to_ms = 9_500
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=matched_to_ms)))
    await sched.submit(100.0, prefer=None, attempt=1)
    await settle(sched)

    answer = recognized(sched)
    assert answer.clip_s == Config().audio.ring_s
    assert answer.measured_at() == 100.0 - (20.0 - 9.5)


async def test_an_answer_from_a_replaced_belief_is_dropped() -> None:
    generation = SessionGeneration()
    sched = scheduler(generation=generation)
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    generation.bump()

    assert sched.take() is None


async def test_an_answer_about_a_replaced_belief_still_costs_its_call() -> None:
    generation = SessionGeneration()
    sched = scheduler(generation=generation)
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)
    await settle(sched)

    generation.bump()
    assert sched.take() is None

    assert scheduled(sched).attempts == 1


async def test_a_call_that_raised_is_an_answer_rather_than_a_crash() -> None:
    class _Exploding(_Identifier):
        async def identify(self, wav: bytes, /) -> IdentifyOutcome:
            raise RuntimeError("boom")

    sched = scheduler(_Exploding())
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)
    await settle(sched)

    answer = sched.take()

    assert isinstance(answer, Unidentified)
    assert isinstance(answer.outcome, Unreachable)


async def test_nothing_comes_back_before_the_call_does() -> None:
    sched = scheduler()
    await sched.submit(0.0, prefer=None)

    assert sched.take() is None
    await settle(sched)
    assert sched.take() is not None


async def test_a_rejected_answer_keeps_the_attempts_moving() -> None:
    sched = scheduler()
    sched.schedule(0.0, "needle_down")

    outcome = sched.rejected(now=20.0)

    assert outcome == Retrying(attempts=1, due=scheduled(sched).due)
    assert scheduled(sched).due > 20.0


async def test_using_every_attempt_gives_up() -> None:
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    spent = Config().identify.max_attempts
    for _ in range(spent - 1):
        sched.rejected(now=20.0)

    assert sched.rejected(now=20.0) == GaveUp(attempts=spent)
    assert sched.pending is None


async def test_a_rejection_with_nothing_waiting_says_so() -> None:
    sched = scheduler()

    assert sched.rejected(now=20.0) is None


async def test_an_interrupted_identification_resumes_on_what_is_left() -> None:
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    sched.rejected(now=10.0)

    interrupted = sched.interrupt("gap")
    assert sched.pending is None

    assert interrupted is not None
    sched.resume(50.0, interrupted)
    assert scheduled(sched).attempts == 1
    assert scheduled(sched).due == 50.0 + Config().audio.clip_s


async def test_an_interrupted_call_counts_its_attempt() -> None:
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)

    interrupted = sched.interrupt("gap")

    assert interrupted is not None
    assert interrupted.attempts == 1
