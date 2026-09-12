"""What a refusal costs, with the client and the schedule driven together.

The client is what knows it has been told no, and the schedule is what decides
what that costs, so the rule only exists where the two meet. Each half used to
be tested against a stand-in for the other — ``test_acrcloud.py`` against the
client alone, ``tests/analyze/test_album.py`` against a fake service — and
nothing covered them together.

A refusal is not an answer about the audio, so it counts no attempt and
the next one waits out however long the service asked for.
"""

from __future__ import annotations

from collections.abc import Sequence

from now_spinning.analyze.resolve import Resolution
from now_spinning.analyze.scheduler import IdentifyScheduler, Unrecognized
from now_spinning.audio.clips import Clip
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import Identification, Refused
from tests.fakes import FakeAcrEndpoint, acr_client_against, clip_of

_QUOTA_EXCEEDED = {"status": {"code": 3003, "msg": "limit exceeded"}}
_NO_RESULT = {"status": {"code": 1001, "msg": "No result"}}


def _scheduler_over(client: object) -> IdentifyScheduler:
    async def resolve(
        idents: Sequence[Identification], prefer: TrackRef | None
    ) -> Resolution | None:
        return None

    def clip(seconds: float) -> Clip:
        return clip_of()

    config = Config()
    return IdentifyScheduler(
        config.audio,
        config.identify,
        client,  # pyright: ignore[reportArgumentType]
        clip=clip,
        resolve=resolve,
        generation=SessionGeneration(),
    )


async def _attempt(sched: IdentifyScheduler, now: float) -> None:
    """One whole attempt: the clip out, the answer back, the accounting."""
    await sched.poll(now, playing=True, prefer=None)
    await sched.wait_for_answer()
    match sched.take():
        case Unrecognized(outcome=Refused() as refusal):
            sched.refused(now, refusal)
        case None:
            pass
        case _:
            sched.rejected(now)


def _due(sched: IdentifyScheduler) -> float:
    assert sched.pending is not None
    return sched.pending.due


def _attempts(sched: IdentifyScheduler) -> int:
    assert sched.pending is not None
    return sched.pending.attempts


# When the one call that reaches the service is made: the first due time.
_REFUSED_AT = Config().audio.clip_s


async def _refused_once() -> tuple[IdentifyScheduler, FakeAcrEndpoint]:
    client, endpoint = acr_client_against(_QUOTA_EXCEEDED)
    sched = _scheduler_over(client)
    sched.schedule(0.0, "needle_down")
    await _attempt(sched, _REFUSED_AT)
    return sched, endpoint


async def test_a_refusal_reaches_the_service_once() -> None:
    sched, endpoint = await _refused_once()

    # The client refuses to call again while it is cooling off, and the
    # schedule stops asking it to.
    await _attempt(sched, _due(sched))
    await _attempt(sched, _due(sched))

    assert endpoint.requests == 1


async def test_a_refusal_pushes_the_next_attempt_past_the_cool_off() -> None:
    sched, _ = await _refused_once()

    # The refusal itself sets the next due time, so nothing asks again in the
    # meantime and no clip is taken for a call that would not be served.
    assert _due(sched) > _REFUSED_AT + 500.0


async def test_waiting_out_a_cool_off_spends_no_further_attempts() -> None:
    sched, _ = await _refused_once()
    spent = _attempts(sched)

    for _ in range(3):
        await _attempt(sched, _due(sched))

    assert _attempts(sched) == spent


async def test_the_refusal_itself_costs_no_attempt() -> None:
    # The call reached no fingerprint, so counting it would leave the track
    # unidentified once the refusal lifts, its attempts used on nothing.
    sched, _ = await _refused_once()

    assert _attempts(sched) == 0


async def test_a_no_match_keeps_the_service_being_asked() -> None:
    client, endpoint = acr_client_against(_NO_RESULT)
    sched = _scheduler_over(client)
    sched.schedule(0.0, "needle_down")

    for _ in range(3):
        await _attempt(sched, _due(sched))

    # No cool-off, so every retry is a real call, each costing an attempt.
    assert endpoint.requests == 3
    assert _attempts(sched) == 3
