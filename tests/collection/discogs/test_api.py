import asyncio
import heapq
import time
from itertools import pairwise

import httpx2
import pytest

from now_spinning.collection.discogs import DiscogsSource, Pacer, RateLimit
from now_spinning.config import DiscogsConfig
from tests.collection.discogs.fakes import (
    NO_THROTTLE,
    FakeDiscogs,
    listing_entry,
    release_document,
)


async def test_the_token_goes_in_a_header_and_never_in_the_url() -> None:
    discogs = FakeDiscogs(collections={"tomer": []})

    await DiscogsSource(
        DiscogsConfig(),
        "s3cret",
        client=discogs.client(),
        rate_limit=NO_THROTTLE,
    ).fetch_all()

    assert set(discogs.tokens) == {"Discogs token=s3cret"}
    assert not any("s3cret" in path for path in discogs.paths)


async def test_requests_are_spaced_to_stay_inside_the_rate_limit() -> None:
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(2)]},
        releases={1: release_document(1, "One"), 2: release_document(2, "Two")},
    )

    started = time.monotonic()
    await DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=discogs.client(),
        rate_limit=RateLimit(min_request_interval_s=0.05),
    ).fetch_all()

    assert time.monotonic() - started >= 0.1


async def test_a_rate_limited_request_is_made_again_after_the_wait() -> None:
    discogs = FakeDiscogs(collections={"tomer": []})
    answers = [httpx2.Response(429, headers={"Retry-After": "0"})]

    def _refuse_once(request: httpx2.Request) -> httpx2.Response:
        return answers.pop() if answers else discogs.answer(request)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_refuse_once))
    releases = await DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=client,
        rate_limit=NO_THROTTLE,
    ).fetch_all()

    assert list(releases) == []
    assert discogs.paths == ["/users/tomer/collection/folders/0/releases"]


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        return httpx2.Response(429)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(httpx2.HTTPStatusError):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=client,
            rate_limit=RateLimit(
                min_request_interval_s=0.0, max_waits=2, default_retry_after_s=0.0
            ),
        ).fetch_all()

    assert refusals == 3


async def test_an_error_from_discogs_reaches_the_caller() -> None:
    def _fail(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_fail))

    with pytest.raises(httpx2.HTTPStatusError):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=client,
            rate_limit=NO_THROTTLE,
        ).fetch_all()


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


async def test_a_company_page_during_a_pass_is_paced_with_the_pass() -> None:
    virtual_time = VirtualTime()
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(2)]},
        releases={1: release_document(1, "One"), 2: release_document(2, "Two")},
        labels={7: {"id": 7, "contact_info": "Haarlem"}},
        clock=virtual_time.clock,
    )
    interval_s = 1.0
    source = DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=discogs.client(),
        pacer=paced(virtual_time, interval_s),
    )

    await asyncio.gather(source.fetch_all(), source.contact(7))

    assert len(discogs.answered_at) == 4
    gaps = [later - earlier for earlier, later in pairwise(discogs.answered_at)]
    assert all(gap >= interval_s for gap in gaps), gaps


async def test_a_second_source_handed_the_pacer_is_paced_as_one() -> None:
    virtual_time = VirtualTime()
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: release_document(1, "One")},
        labels={7: {"id": 7, "contact_info": "Haarlem"}},
        clock=virtual_time.clock,
    )
    interval_s = 1.0
    config = DiscogsConfig(usernames=["tomer"])
    release_source = DiscogsSource(
        config,
        "token",
        client=discogs.client(),
        pacer=paced(virtual_time, interval_s),
    )
    contact_source = DiscogsSource(
        config, "token", client=discogs.client(), pacer=release_source.pacer
    )

    await asyncio.gather(release_source.fetch_all(), contact_source.contact(7))

    gaps = [later - earlier for earlier, later in pairwise(discogs.answered_at)]
    assert len(gaps) == 2
    assert all(gap >= interval_s for gap in gaps), gaps
