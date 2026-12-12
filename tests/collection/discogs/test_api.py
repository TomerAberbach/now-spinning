import asyncio
import time
from itertools import pairwise

import httpx2
import pytest

from now_spinning.collection.discogs import DiscogsSource
from now_spinning.collection.pacing import Pacer, RateLimit
from now_spinning.config import DiscogsConfig, WrongSecret
from tests.collection.discogs.fakes import (
    FakeDiscogs,
    listing_entry,
    release_document,
)
from tests.collection.fakes import NO_THROTTLE, VirtualTime, paced


async def test_the_token_goes_in_a_header_and_never_in_the_url() -> None:
    discogs = FakeDiscogs(collections={"tomer": []})

    await DiscogsSource(
        DiscogsConfig(),
        "s3cret",
        transport=discogs.transport(),
        pacer=Pacer(NO_THROTTLE),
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
        transport=discogs.transport(),
        pacer=Pacer(RateLimit(min_request_interval_s=0.05)),
    ).fetch_all()

    assert time.monotonic() - started >= 0.1


async def test_a_rate_limited_request_is_made_again_after_the_wait() -> None:
    discogs = FakeDiscogs(collections={"tomer": []})
    answers = [httpx2.Response(429, headers={"Retry-After": "0"})]

    def _refuse_once(request: httpx2.Request) -> httpx2.Response:
        return answers.pop() if answers else discogs.answer(request)

    transport = httpx2.MockTransport(_refuse_once)
    releases = await DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        transport=transport,
        pacer=Pacer(NO_THROTTLE),
    ).fetch_all()

    assert list(releases) == []
    assert discogs.paths == ["/users/tomer/collection/folders/0/releases"]


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        return httpx2.Response(429)

    transport = httpx2.MockTransport(_always_refuse)

    with pytest.raises(httpx2.HTTPStatusError):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            transport=transport,
            pacer=Pacer(
                RateLimit(
                    min_request_interval_s=0.0, max_waits=2, default_retry_after_s=0.0
                )
            ),
        ).fetch_all()

    assert refusals == 3


async def test_an_error_from_discogs_reaches_the_caller() -> None:
    def _fail(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    transport = httpx2.MockTransport(_fail)

    with pytest.raises(httpx2.HTTPStatusError):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            transport=transport,
            pacer=Pacer(NO_THROTTLE),
        ).fetch_all()


async def test_a_refused_token_names_the_variable_to_fix() -> None:
    refuses = httpx2.MockTransport(lambda request: httpx2.Response(401))
    source = DiscogsSource(
        DiscogsConfig(), "expired", transport=refuses, pacer=Pacer(NO_THROTTLE)
    )

    with pytest.raises(WrongSecret, match="DISCOGS_TOKEN"):
        await source.fetch_all()


async def test_a_company_page_during_a_fetch_is_paced_with_the_fetch() -> None:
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
        transport=discogs.transport(),
        pacer=paced(virtual_time, interval_s),
    )

    await asyncio.gather(source.fetch_all(), source.contact(7))

    assert len(discogs.answered_at) == 4
    gaps = [later - earlier for earlier, later in pairwise(discogs.answered_at)]
    assert all(gap >= interval_s for gap in gaps), gaps


async def test_a_refusal_holds_back_every_request_paced_with_it() -> None:
    virtual_time = VirtualTime()
    retry_after_s = 30.0
    answered: list[tuple[str, float]] = []

    def _refuse_the_first(request: httpx2.Request) -> httpx2.Response:
        answered.append((request.url.path, virtual_time.now))
        if len(answered) == 1:
            return httpx2.Response(429, headers={"Retry-After": str(retry_after_s)})
        return httpx2.Response(200, json={"id": 7, "contact_info": "Haarlem"})

    source = DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        transport=httpx2.MockTransport(_refuse_the_first),
        pacer=paced(virtual_time, 1.0),
    )

    await asyncio.gather(source.contact(7), source.contact(8))

    refused_at = answered[0][1]
    assert all(at >= refused_at + retry_after_s for _, at in answered[1:]), answered
