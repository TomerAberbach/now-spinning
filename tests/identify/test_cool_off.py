"""What a refusal costs, with the client and the schedule driven together.

The cool-off rule is enforced in two places — the client stops calling
(``AcrClient.cool_off_remaining_s``) and the schedule stops spending attempts
on calls that will not happen (``IdentifyScheduler.poll``) — and until now each
half was tested against a stand-in for the other: ``test_acrcloud.py`` reads
the client's property directly, and ``tests/analysis/test_album.py`` drives the
schedule with a fake whose property is whatever the test set. Nothing covered
the two of them meeting, which is where the rule actually lives.

These pin the behaviour as it is today, including the part that is wrong: the
refusal that *starts* a cool-off is charged an attempt, because the schedule
cannot tell the refusal from a no-match.
"""

from __future__ import annotations

from record_keeper.config import Config
from record_keeper.identify.identification import Identification
from record_keeper.identify.scheduler import Context, IdentifyScheduler
from tests.fakes import FakeAcrEndpoint, acr_client_against, wait_for_identify

_QUOTA_EXCEEDED = {"status": {"code": 3003, "msg": "limit exceeded"}}
_NO_RESULT = {"status": {"code": 1001, "msg": "No result"}}


def _scheduler_over(client: object) -> IdentifyScheduler:
    async def resolve(ident: Identification, prefer: Context) -> None:
        return None

    def clip(seconds: float) -> bytes:
        return b"wav"

    return IdentifyScheduler(
        Config(),
        client,  # pyright: ignore[reportArgumentType]
        clip=clip,
        resolve=resolve,
    )


async def _attempt(sched: IdentifyScheduler, now: float) -> None:
    """One whole attempt: the clip out, the answer back, the book-keeping."""
    await sched.poll(now, playing=True, prefer=None, epoch=0)
    await wait_for_identify(sched)
    if sched.take(0) is not None:
        sched.rejected(now)


def _due(sched: IdentifyScheduler) -> float:
    assert sched.pending is not None
    return sched.pending.due


def _attempts(sched: IdentifyScheduler) -> int:
    assert sched.pending is not None
    return sched.pending.attempts


async def _refused_once() -> tuple[IdentifyScheduler, FakeAcrEndpoint]:
    client, endpoint = acr_client_against(_QUOTA_EXCEEDED)
    sched = _scheduler_over(client)
    sched.schedule(0.0, "needle_down")
    await _attempt(sched, _due(sched))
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
    refused_at = _due(sched)

    await sched.poll(refused_at, playing=True, prefer=None, epoch=0)

    # Far enough out that the cool-off has run its course by then.
    assert _due(sched) > refused_at + 500.0


async def test_waiting_out_a_cool_off_spends_no_further_attempts() -> None:
    sched, _ = await _refused_once()
    spent = _attempts(sched)

    for _ in range(3):
        await _attempt(sched, _due(sched))

    assert _attempts(sched) == spent


async def test_the_refusal_itself_is_charged_an_attempt() -> None:
    # Today's behaviour, and the bug: the call that triggered the cool-off
    # reached a service that answered "no", so the budget is spent on it. The
    # schedule cannot tell it from a no-match, because both arrive as None.
    sched, _ = await _refused_once()

    assert _attempts(sched) == 1


async def test_a_no_match_keeps_the_service_being_asked() -> None:
    client, endpoint = acr_client_against(_NO_RESULT)
    sched = _scheduler_over(client)
    sched.schedule(0.0, "needle_down")

    for _ in range(3):
        await _attempt(sched, _due(sched))

    # No cool-off, so every retry is a real call, each costing an attempt.
    assert endpoint.requests == 3
    assert _attempts(sched) == 3
