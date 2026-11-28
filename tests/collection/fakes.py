import asyncio
import heapq
from collections.abc import Callable
from datetime import timedelta

from now_spinning.clock import utc_now
from now_spinning.collection.cache import Fetched
from now_spinning.collection.pacing import Pacer, RateLimit
from now_spinning.collection.release import Release
from now_spinning.collection.source import AsPublished, ReleaseSource


class FakeReleaseSource(ReleaseSource):
    def __init__(
        self,
        *,
        all_releases: list[Release] | Exception | None = None,
        additions: list[Release] | Exception | None = None,
    ):
        self._all_releases = all_releases
        self._additions = additions
        self.asked_about: list[set[int]] = []

    async def fetch_all(
        self, fetched: Callable[[int], None] = lambda _: None
    ) -> AsPublished:
        releases = answer(self._all_releases)
        fetched(len(releases))
        return releases

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        self.asked_about.append(known_ids)
        return answer(self._additions)


def answer(releases_or_error: list[Release] | Exception | None) -> AsPublished:
    if isinstance(releases_or_error, Exception):
        raise releases_or_error
    return AsPublished(releases_or_error or ())


def fetched(*releases: Release, age_s: float = 0.0) -> Fetched:
    return Fetched(AsPublished(releases), utc_now() - timedelta(seconds=age_s))


NO_THROTTLE = RateLimit(min_request_interval_s=0.0, default_retry_after_s=0.0)
"""Space requests and wait out refusals as closely as a test is willing to wait.

The interval a process runs at is a second, which is each service's cap rather
than anything these tests are about.
"""


class VirtualTime:
    """A clock that moves only when something sleeps on it, waking the sleeper
    due first before the clock passes it."""

    def __init__(self) -> None:
        self.now = 0.0
        self._due: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        due = self.now + seconds
        heapq.heappush(self._due, due)
        while self._due[0] != due:
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        heapq.heappop(self._due)
        self.now = max(self.now, due)


def paced(virtual_time: VirtualTime, interval_s: float) -> Pacer:
    return Pacer(
        RateLimit(min_request_interval_s=interval_s),
        clock=virtual_time.clock,
        sleep=virtual_time.sleep,
    )
