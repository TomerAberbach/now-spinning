from __future__ import annotations

from collections.abc import Sequence

from now_spinning.analyze.identify_scheduler import (
    IdentifyScheduler,
    ScheduleReason,
    Unidentified,
)
from now_spinning.analyze.resolve import Resolution
from now_spinning.audio.clips import Clip
from now_spinning.collection.release import TrackRef
from now_spinning.config import Config
from now_spinning.generation import SessionGeneration
from now_spinning.identify.identification import Identification, Refused
from tests.fakes import FakeAcrEndpoint, acr_client_against, clip_of


async def test_a_refusal_reaches_the_service_once() -> None:
    scheduler, endpoint = await _refused_once()

    await _attempt(scheduler, _due(scheduler))
    await _attempt(scheduler, _due(scheduler))

    assert endpoint.requests == 1


async def test_a_refusal_pushes_the_next_attempt_past_the_cool_off() -> None:
    scheduler, _ = await _refused_once()

    assert _due(scheduler) > _REFUSED_AT + 500.0


async def test_waiting_out_a_cool_off_spends_no_further_attempts() -> None:
    scheduler, _ = await _refused_once()
    spent = _attempts(scheduler)

    for _ in range(3):
        await _attempt(scheduler, _due(scheduler))

    assert _attempts(scheduler) == spent


async def test_the_refusal_itself_costs_no_attempt() -> None:
    scheduler, _ = await _refused_once()

    assert _attempts(scheduler) == 0


async def _refused_once() -> tuple[IdentifyScheduler, FakeAcrEndpoint]:
    identifier, endpoint = acr_client_against(_QUOTA_EXCEEDED)
    scheduler = _scheduler_over(identifier)
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await _attempt(scheduler, _REFUSED_AT)
    return scheduler, endpoint


_QUOTA_EXCEEDED = {"status": {"code": 3003, "msg": "limit exceeded"}}
_REFUSED_AT = Config().audio.min_clip_s


async def test_a_no_match_keeps_the_service_being_asked() -> None:
    identifier, endpoint = acr_client_against(_NO_RESULT)
    scheduler = _scheduler_over(identifier)
    scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    for _ in range(3):
        await _attempt(scheduler, _due(scheduler))

    assert endpoint.requests == 3
    assert _attempts(scheduler) == 3


def _scheduler_over(identifier: object) -> IdentifyScheduler:
    async def resolve(
        identifications: Sequence[Identification], preferred_track_ref: TrackRef | None
    ) -> Resolution | None:
        return None

    def make_clip(seconds: float) -> Clip:
        return clip_of()

    config = Config()
    return IdentifyScheduler(
        config.audio,
        config.identify,
        identifier,  # pyright: ignore[reportArgumentType]
        make_clip=make_clip,
        resolve=resolve,
        session_generation=SessionGeneration(),
    )


async def _attempt(scheduler: IdentifyScheduler, now: float) -> None:
    await scheduler.poll(now, music_since=0.0, preferred_track_ref=None)
    await scheduler.wait_for_answer()
    match scheduler.take():
        case Unidentified(outcome=Refused() as refused):
            scheduler.refused(now, refused)
        case None:
            pass
        case _:
            scheduler.rejected(now)


def _due(scheduler: IdentifyScheduler) -> float:
    assert scheduler.pending_identify is not None
    return scheduler.pending_identify.due


def _attempts(scheduler: IdentifyScheduler) -> int:
    assert scheduler.pending_identify is not None
    return scheduler.pending_identify.attempts


_NO_RESULT = {"status": {"code": 1001, "msg": "No result"}}
