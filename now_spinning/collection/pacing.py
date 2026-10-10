"""The spacing of requests to a service that counts them."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx2


@dataclass(frozen=True)
class RateLimit:
    min_request_interval_s: float = 1.0
    max_waits: int = 2
    """How many refusals are waited out before one is raised."""
    default_retry_after_s: float = 60.0
    """The wait where the service names none."""


class Pacer:
    """The spacing of requests under one identity. A service counts every
    request the identity makes, so every client of it shares one pacer."""

    def __init__(
        self,
        rate_limit: RateLimit,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        """``clock`` and ``sleep`` are the pacer's own, so a test can pace on
        a virtual clock rather than wait the intervals out."""
        self.rate_limit = rate_limit
        self._clock = clock
        self._sleep = sleep
        self._next_request_at = 0.0

    async def wait_for_a_slot(self) -> None:
        # The slot is taken before the wait, so two callers waiting together
        # take two slots.
        now = self._clock()
        slot = max(now, self._next_request_at)
        self._next_request_at = slot + self.rate_limit.min_request_interval_s
        if slot > now:
            await self._sleep(slot - now)

    async def send(
        self,
        request: Callable[[], Awaitable[httpx2.Response]],
        *,
        refused: int,
        retry_after_s: Callable[[httpx2.Response, int], float],
    ) -> httpx2.Response:
        """``request`` in a slot, sent again after each ``refused`` answer up
        to ``max_waits``. The last answer is returned, refused or not. A
        refusal holds every slot back, since the service counts the identity
        rather than the one request. ``retry_after_s`` is given the refused
        answer and the waits so far."""
        waits = 0
        while True:
            await self.wait_for_a_slot()
            response = await request()
            if response.status_code != refused or waits >= self.rate_limit.max_waits:
                return response
            self._hold_off(retry_after_s(response, waits))
            waits += 1

    def _hold_off(self, delay_s: float) -> None:
        self._next_request_at = max(self._next_request_at, self._clock() + delay_s)
