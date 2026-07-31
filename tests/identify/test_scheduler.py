"""The ACR call's lifecycle, driven without an orchestrator around it.

The retry budget, deferrals, cool-off and cancellation are exercised through
a whole session in ``tests/test_orchestrator.py``; what is here is the seam
itself — that the schedule holds a clip's own moment and its own epoch, and
hands back an answer only while the session still believes in the record it
was asked about.
"""

from __future__ import annotations

import asyncio

from record_keeper.config import Config
from record_keeper.identify.scheduler import IdentifyScheduler
from record_keeper.models import Identification

IDENT = Identification(
    title="One",
    artist="Artist",
    album="Album",
    acrid="x",
    duration_ms=200_000,
    play_offset_ms=4_000,
    score=90,
)


class _Acr:
    cool_off_remaining_s = 0

    def __init__(self, ident=IDENT):
        self._ident = ident
        self.calls = 0

    async def identify(self, wav):
        self.calls += 1
        return self._ident


def scheduler(acr=None, *, match=None):
    async def resolve(ident, prefer):
        return match

    return IdentifyScheduler(
        Config(), acr or _Acr(), clip=lambda seconds: b"wav", resolve=resolve
    )


async def settle(sched):
    flight = sched._in_flight
    if flight is not None:
        await asyncio.gather(flight.task, return_exceptions=True)


async def test_an_answer_carries_the_moment_its_clip_was_taken():
    """Never the moment it came back: ACR measures against the clip it was
    sent, so the reply's own time would slide every track start later."""
    sched = scheduler()
    await sched.submit(100.0, prefer=None, epoch=1)
    await settle(sched)

    answer = sched.take(epoch=1)
    assert answer.captured_at == 100.0
    assert answer.ident is IDENT


async def test_an_answer_from_a_replaced_belief_is_dropped():
    sched = scheduler()
    await sched.submit(100.0, prefer=None, epoch=1)
    await settle(sched)

    assert sched.take(epoch=2) is None


async def test_nothing_comes_back_before_the_call_does():
    sched = scheduler()
    await sched.submit(0.0, prefer=None, epoch=0)

    assert sched.take(epoch=0) is None  # still on the network
    await settle(sched)
    assert sched.take(epoch=0) is not None


async def test_a_rejected_answer_keeps_the_budget_moving():
    sched = scheduler()
    sched.schedule(0.0, "needle_down")

    assert sched.rejected(now=20.0) is False  # retrying, hold the events
    assert sched.pending.attempts == 1
    assert sched.pending.due > 20.0


async def test_a_spent_budget_gives_up_and_releases_held_events():
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    for _ in range(Config().acr.identify_max_attempts - 1):
        sched.rejected(now=20.0)

    assert sched.rejected(now=20.0) is True
    assert sched.pending is None


async def test_a_suspended_identification_resumes_on_what_is_left():
    sched = scheduler()
    sched.schedule(0.0, "needle_down")
    sched.rejected(now=10.0)  # one attempt spent

    suspended = sched.suspend()
    assert sched.pending is None

    sched.resume(50.0, suspended)
    assert sched.pending.attempts == 1
    assert sched.pending.due == 50.0 + Config().audio.sample_s
