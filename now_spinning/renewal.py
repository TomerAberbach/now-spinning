from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import TracebackType
from typing import Self

from . import journal
from .clock import utc_now
from .journal import entries
from .progress import Report


class Renewable(StrEnum):
    """A cache that can be filled again from its source."""

    COLLECTION = "collection"
    WORKS = "works"
    PLACES = "places"


COOL_OFFS = {
    Renewable.COLLECTION: timedelta(minutes=15),
    Renewable.PLACES: timedelta(hours=1),
    Renewable.WORKS: timedelta(hours=24),
}
"""How long after a renewal begins the next is refused. Anyone who reaches the process
can ask, and each source limits how often it answers."""

FAILED_COOL_OFF = timedelta(minutes=15)
"""From a failure, where that ends before the cool-off does."""


@dataclass(frozen=True)
class Progress:
    """How many releases, titles or companies a renewal has gone through."""

    done: int = 0
    total: int | None = None
    """None where the source doesn't say."""


@dataclass(frozen=True)
class Finished:
    at: datetime
    error: str | None
    """Why it failed. None where it succeeded."""


@dataclass(frozen=True)
class RenewalStatus:
    running: Progress | None = None
    last: Finished | None = None
    """The last to finish in this process."""
    available_at: datetime | None = None
    """When the next is taken. None, or past, where one is taken now."""


Renewal = Callable[[Report], Awaitable[str | None]]
"""Answers why it failed, or None where it succeeded."""


@dataclass(frozen=True)
class RenewalStarted:
    renewable: Renewable


@dataclass(frozen=True)
class RenewalRefused:
    detail: str


RenewalReply = RenewalStarted | RenewalRefused


class Renewals:
    """One renewal of each kind at a time, each followed by its cool-off."""

    def __init__(
        self,
        renewals: Mapping[Renewable, Renewal],
        show: Callable[[Mapping[Renewable, RenewalStatus]], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = utc_now,
    ):
        """A renewal absent from ``renewals`` is off. ``show`` is told the
        statuses as they change."""
        self._renewals = renewals
        self._show = show
        self._clock = clock
        self._wall_clock = wall_clock
        self._statuses = {renewable: RenewalStatus() for renewable in renewals}
        self._available_at: dict[Renewable, float] = {}
        self._closing = False
        self._tasks: set[asyncio.Task[None]] = set()

    async def __aenter__(self) -> Self:
        self._show(dict(self._statuses))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._closing = True
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def request(self, renewable: Renewable) -> RenewalReply:
        if self._closing:
            return RenewalRefused("the process is stopping")
        if renewable not in self._renewals:
            return RenewalRefused(f"{renewable} is off")
        if self._statuses[renewable].running is not None:
            return RenewalRefused(f"{renewable} is being renewed")
        now = self._clock()
        left_s = self._available_at.get(renewable, now) - now
        if left_s > 0:
            return RenewalRefused(f"available again in {_minutes(left_s)}")
        cool_off = COOL_OFFS[renewable]
        self._available_at[renewable] = now + cool_off.total_seconds()
        self._become(
            renewable,
            running=Progress(),
            available_at=self._wall_clock() + cool_off,
        )
        journal.write(entries.RenewalStarted(renewable=renewable))
        task = asyncio.create_task(self._renew(renewable), name=f"renew-{renewable}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return RenewalStarted(renewable)

    async def _renew(self, renewable: Renewable) -> None:
        def report(done: int, total: int | None) -> None:
            self._become(renewable, running=Progress(done, total))

        try:
            error = await self._renewals[renewable](report)
        except asyncio.CancelledError:
            journal.write(entries.RenewalFinished(renewable=renewable, error="stopped"))
            raise
        except Exception as raised:
            journal.write(entries.OffloadFailed.of(raised, task=f"renew-{renewable}"))
            error = type(raised).__name__
        journal.write(entries.RenewalFinished(renewable=renewable, error=error))
        self._become(
            renewable,
            running=None,
            last=Finished(self._wall_clock(), error),
            available_at=self._available_after(renewable, error),
        )

    def _available_after(self, renewable: Renewable, error: str | None) -> datetime:
        """Kept on the monotonic clock too, which a step of the wall clock
        leaves alone."""
        now = self._clock()
        at = self._available_at[renewable]
        if error is not None:
            at = min(at, now + FAILED_COOL_OFF.total_seconds())
        self._available_at[renewable] = at
        return self._wall_clock() + timedelta(seconds=at - now)

    def _become(
        self,
        renewable: Renewable,
        *,
        running: Progress | None,
        last: Finished | None = None,
        available_at: datetime | None = None,
    ) -> None:
        status = self._statuses[renewable]
        self._statuses[renewable] = RenewalStatus(
            running, last or status.last, available_at or status.available_at
        )
        self._show(dict(self._statuses))


def _minutes(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"
