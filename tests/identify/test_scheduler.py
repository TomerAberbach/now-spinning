"""An identify call's lifecycle, driven without a session around it.

The retries, deferrals, cool-off and cancellation are exercised through
a whole session in ``tests/analyze/test_album.py``; what is here is the
scheduler's own contract — that the schedule holds a clip's own moment and the
generation it was stamped with, and hands back an answer only while the
session still believes in the record it was asked about.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from now_spinning.audio.clips import Clip
from now_spinning.collection.collection import Match
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    NoMatch,
)
from now_spinning.identify.scheduler import (
    GaveUp,
    IdentifyAnswer,
    IdentifyScheduler,
    PendingIdentify,
    Resolution,
    Retrying,
)
from tests.fakes import clip_of

IDENT = Identification(
    title="One",
    artist="Artist",
    album="Album",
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
        return NoMatch() if self._ident is None else Matched((self._ident,))

    async def aclose(self) -> None:
        pass


def scheduler(
    identifier: _Identifier | None = None,
    *,
    match: Match | None = None,
    generation: SessionGeneration | None = None,
) -> IdentifyScheduler[TrackRef, Match]:
    async def resolve(
        idents: Sequence[Identification], prefer: TrackRef | None
    ) -> Resolution[Match] | None:
        if match is None:
            return None
        return Resolution(identification=idents[0], resolved=match)

    def clip(seconds: float) -> Clip:
        return clip_of()

    return IdentifyScheduler[TrackRef, Match](
        Config(),
        identifier or _Identifier(),
        clip=clip,
        resolve=resolve,
        generation=generation or SessionGeneration(),
    )


def answered(sched: IdentifyScheduler[TrackRef, Match]) -> IdentifyAnswer[Match]:
    """The answer waiting on the scheduler."""
    answer = sched.take()
    assert answer is not None
    return answer


def nonnull(ident: Identification | None) -> Identification:
    """The recording an answer is about, where a test knows it named one."""
    assert ident is not None
    return ident


def scheduled(sched: IdentifyScheduler[TrackRef, Match]) -> PendingIdentify:
    """The identification the scheduler is holding."""
    assert sched.pending is not None
    return sched.pending


async def settle(sched: IdentifyScheduler[TrackRef, Match]) -> None:
    await sched.wait_for_answer()


async def test_an_answer_carries_the_moment_its_clip_was_taken() -> None:
    """Never the moment it came back: the offset is measured against the clip it was
    sent, so the reply's own time would slide every track start later."""
    sched = scheduler()
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = answered(sched)
    assert answer.captured_at == 100.0
    assert answer.ident is IDENT


async def test_the_anchor_backs_off_the_clip_the_identifier_left_unmatched() -> None:
    """A 12 s clip matched to 9.5 s in was measured 2.5 s before it ended."""
    matched_to_ms = 9_500
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=matched_to_ms)))
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = answered(sched)
    assert answer.clip_s == 12.0
    assert answer.measured_at(nonnull(answer.ident)) == 97.5


async def test_the_clip_ends_the_anchor_when_the_matched_region_is_unknown() -> None:
    """An identifier that reports no region leaves the clip's end the closest
    moment there is."""
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=None)))
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    answer = answered(sched)
    assert answer.measured_at(nonnull(answer.ident)) == 100.0


async def test_a_retry_over_the_whole_ring_anchors_where_the_match_ended() -> None:
    """The clip a retry sends is the ring, not ``clip_s``, so an anchor taken
    from the clip's length would move with the attempt rather than the music."""
    matched_to_ms = 9_500
    sched = scheduler(_Identifier(replace(IDENT, sample_end_ms=matched_to_ms)))
    await sched.submit(100.0, prefer=None, attempt=1)
    await settle(sched)

    answer = answered(sched)
    assert answer.clip_s == Config().audio.ring_s
    assert answer.measured_at(nonnull(answer.ident)) == 100.0 - (20.0 - 9.5)


async def test_an_answer_from_a_replaced_belief_is_dropped() -> None:
    generation = SessionGeneration()
    sched = scheduler(generation=generation)
    await sched.submit(100.0, prefer=None)
    await settle(sched)

    generation.bump()  # a needle drop, a seed: whatever was asked about is gone

    assert sched.take() is None


async def test_an_answer_about_a_replaced_belief_still_costs_its_call() -> None:
    # It went out, so its attempt counts. Leaving it uncounted would let a side
    # that keeps moving the needle identify forever without reaching the cap.
    generation = SessionGeneration()
    sched = scheduler(generation=generation)
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)
    await settle(sched)

    generation.bump()
    assert sched.take() is None

    assert scheduled(sched).attempts == 1


async def test_a_call_that_raised_is_an_answer_rather_than_a_crash() -> None:
    # Left to propagate it comes out of take() and into the analysis loop,
    # ending the session over one failed call.
    class _Exploding(_Identifier):
        async def identify(self, wav: bytes, /) -> IdentifyOutcome:
            raise RuntimeError("boom")

    sched = scheduler(_Exploding())
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)
    await settle(sched)

    answer = sched.take()

    assert answer is not None
    assert answer.ident is None  # nothing was identified, and nothing crashed


async def test_nothing_comes_back_before_the_call_does() -> None:
    sched = scheduler()
    await sched.submit(0.0, prefer=None)

    assert sched.take() is None  # still on the network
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
    sched.rejected(now=10.0)  # one attempt spent

    interrupted = sched.interrupt("gap")
    assert sched.pending is None

    assert interrupted is not None
    sched.resume(50.0, interrupted)
    assert scheduled(sched).attempts == 1
    assert scheduled(sched).due == 50.0 + Config().audio.clip_s


async def test_an_interrupted_call_counts_its_attempt() -> None:
    # It went out, so its attempt counts: a side flapping in and out of quiet
    # cannot interrupt and re-schedule forever without reaching the cap.
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    await sched.submit(12.0, prefer=None)

    interrupted = sched.interrupt("gap")

    assert interrupted is not None
    assert interrupted.attempts == 1
