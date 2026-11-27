import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest

from now_spinning.progress import Report
from now_spinning.renewal import (
    COOL_OFFS,
    FAILED_COOL_OFF,
    Finished,
    Progress,
    Renewable,
    Renewal,
    RenewalRefused,
    Renewals,
    RenewalStarted,
    RenewalStatus,
)

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


class FakeTime:
    def __init__(self) -> None:
        self.t = 0.0

    def advance(self, by: timedelta) -> None:
        self.t += by.total_seconds()

    def monotonic(self) -> float:
        return self.t

    def wall(self) -> datetime:
        return NOW + timedelta(seconds=self.t)


async def succeeds(_: Report) -> str | None:
    return None


async def fails(_: Report) -> str | None:
    return "unreachable"


async def raises(_: Report) -> str | None:
    raise OSError("broken")


async def never_ends(report: Report) -> str | None:
    report(8, 57)
    await asyncio.Event().wait()


class Shown:
    def __init__(self) -> None:
        self.statuses: Mapping[Renewable, RenewalStatus] = {}

    def show(self, statuses: Mapping[Renewable, RenewalStatus]) -> None:
        self.statuses = statuses

    async def finished(self, renewable: Renewable) -> RenewalStatus:
        async with asyncio.timeout(2):
            while (status := self.statuses[renewable]).running is not None:
                await asyncio.sleep(0)
        return status


async def test_a_renewal_that_is_off_is_refused_and_has_no_status() -> None:
    shown = Shown()

    async with Renewals({Renewable.COLLECTION: succeeds}, shown.show) as renewals:
        reply = renewals.request(Renewable.WORKS)

    assert reply == RenewalRefused("works is off")
    assert list(shown.statuses) == [Renewable.COLLECTION]


async def test_a_renewal_under_way_shows_its_progress_and_refuses_another() -> None:
    shown = Shown()

    async with Renewals({Renewable.WORKS: never_ends}, shown.show) as renewals:
        first = renewals.request(Renewable.WORKS)
        await asyncio.sleep(0)
        second = renewals.request(Renewable.WORKS)

    assert first == RenewalStarted(Renewable.WORKS)
    assert isinstance(second, RenewalRefused)
    assert shown.statuses[Renewable.WORKS].running == Progress(8, 57)


@pytest.mark.parametrize("renewable", list(Renewable))
async def test_a_renewal_is_refused_until_its_cool_off_ends(
    renewable: Renewable,
) -> None:
    shown, fake_time = Shown(), FakeTime()

    async with Renewals(
        {renewable: succeeds},
        shown.show,
        clock=fake_time.monotonic,
        wall_clock=fake_time.wall,
    ) as renewals:
        renewals.request(renewable)
        finished = await shown.finished(renewable)
        fake_time.advance(COOL_OFFS[renewable] - timedelta(seconds=1))
        early = renewals.request(renewable)
        fake_time.advance(timedelta(seconds=1))
        later = renewals.request(renewable)

    assert finished.last == Finished(NOW, None)
    assert finished.available_at == NOW + COOL_OFFS[renewable]
    assert early == RenewalRefused("available again in 1 minute")
    assert later == RenewalStarted(renewable)


@pytest.mark.parametrize(
    "renewal, error",
    [(fails, "unreachable"), (raises, "OSError")],
    ids=["answers why", "raises"],
)
async def test_a_failed_renewal_shows_why_and_cools_off_sooner(
    renewal: Renewal, error: str
) -> None:
    shown, fake_time = Shown(), FakeTime()

    async with Renewals(
        {Renewable.WORKS: renewal},
        shown.show,
        clock=fake_time.monotonic,
        wall_clock=fake_time.wall,
    ) as renewals:
        renewals.request(Renewable.WORKS)
        finished = await shown.finished(Renewable.WORKS)
        fake_time.advance(FAILED_COOL_OFF)
        again = renewals.request(Renewable.WORKS)

    assert finished.last == Finished(NOW, error)
    assert again == RenewalStarted(Renewable.WORKS)


async def test_a_failure_never_lengthens_the_cool_off() -> None:
    shown, fake_time = Shown(), FakeTime()

    async def fails_late(_: Report) -> str | None:
        fake_time.advance(timedelta(minutes=12))
        return "unreachable"

    async with Renewals(
        {Renewable.COLLECTION: fails_late},
        shown.show,
        clock=fake_time.monotonic,
        wall_clock=fake_time.wall,
    ) as renewals:
        renewals.request(Renewable.COLLECTION)
        finished = await shown.finished(Renewable.COLLECTION)

    assert finished.available_at == NOW + COOL_OFFS[Renewable.COLLECTION]
