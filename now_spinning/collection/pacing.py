"""The spacing of requests to a service that counts them."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx2

from .. import journal
from ..clock import utc_now
from ..http import rate_limited, retry_after_s, transient
from ..journal import entries


@dataclass(frozen=True)
class RateLimit:
    min_request_interval_s: float = 1.0
    max_waits: int = 4
    """How many failures of one request are waited out."""
    first_wait_s: float = 5.0
    """The wait after a request's first failure. Each later one doubles the last."""
    window_s: float = 0.0
    """How long a 429 is waited out at least, for the count behind it to reset."""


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
        waited_out: Callable[[int], bool] = transient,
    ) -> httpx2.Response:
        """``request`` in a slot, sent again after each failure whose status is
        ``waited_out``, up to ``max_waits``.

        The last answer is returned, failed or not. A service that could not be
        reached raises at once, because an outage of the network outlasts any wait
        worth making here. ``request`` must be safe to repeat.
        """
        waits = 0
        while True:
            await self.wait_for_a_slot()
            response = await request()
            if waits >= self.rate_limit.max_waits or not waited_out(
                response.status_code
            ):
                return response
            # MusicBrainz sends a Retry-After of 0 while it goes on refusing.
            wait_s = max(
                retry_after_s(response, utc_now()) or 0.0,
                self.rate_limit.first_wait_s * 2**waits,
                self.rate_limit.window_s if rate_limited(response.status_code) else 0.0,
            )
            waits += 1
            journal.write(
                entries.RequestDeferred(
                    host=response.request.url.host,
                    path=response.request.url.path,
                    status=response.status_code,
                    wait_s=wait_s,
                    waits=waits,
                )
            )
            # Every slot waits, because a service counts the identity rather than
            # the one request.
            self._hold_off(wait_s)

    def _hold_off(self, delay_s: float) -> None:
        self._next_request_at = max(self._next_request_at, self._clock() + delay_s)
