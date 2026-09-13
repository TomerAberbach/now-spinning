"""The spacing of requests to a service that counts them."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimit:
    """``max_waits`` is how many refusals are waited out before one is
    raised, and ``default_retry_after_s`` the wait where the service names
    none."""

    min_request_interval_s: float = 1.0
    max_waits: int = 2
    default_retry_after_s: float = 60.0


class Pacer:
    """The spacing of requests under one identity. A service counts every
    request the identity makes, so every client of it shares one pacer."""

    def __init__(
        self,
        rate_limit: RateLimit | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        """``clock`` and ``sleep`` are the pacer's own, so a test can pace on
        a virtual clock rather than wait the intervals out."""
        self.rate_limit = rate_limit or RateLimit()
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
