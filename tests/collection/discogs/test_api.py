"""The transport and its pacing: the rate limit, the token, and an error."""

import time

import httpx2
import pytest

from now_spinning.collection.discogs import DiscogsSource, RateLimit
from now_spinning.config import DiscogsConfig
from tests.collection.discogs.fakes import (
    NO_THROTTLE,
    FakeDiscogs,
    listing_entry,
    release_document,
)


async def test_the_token_goes_in_a_header_and_never_in_the_url() -> None:
    fake = FakeDiscogs(collections={"tomer": []})

    await DiscogsSource(
        DiscogsConfig(),
        "s3cret",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    ).fetch_all()

    assert set(fake.tokens) == {"Discogs token=s3cret"}
    assert not any("s3cret" in path for path in fake.paths)


async def test_requests_are_spaced_to_stay_inside_the_rate_limit() -> None:
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(2)]},
        releases={1: release_document(1, "One"), 2: release_document(2, "Two")},
    )

    started = time.monotonic()
    await DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=fake.client(),
        rate_limit=RateLimit(min_request_interval_s=0.05),
    ).fetch_all()

    # Three requests: the listing and one per release, spaced after the first.
    assert time.monotonic() - started >= 0.1


async def test_a_rate_limited_request_is_made_again_after_the_wait() -> None:
    fake = FakeDiscogs(collections={"tomer": []})
    answers = [httpx2.Response(429, headers={"Retry-After": "0"})]

    def _refuse_once(request: httpx2.Request) -> httpx2.Response:
        return answers.pop() if answers else fake.answer(request)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_refuse_once))
    releases = await DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=client,
        rate_limit=NO_THROTTLE,
    ).fetch_all()

    assert list(releases) == []
    assert fake.paths == ["/users/tomer/collection/folders/0/releases"]


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    """The wait buys a slot for another request, and after the last one there
    is no other request to make."""
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        # No Retry-After, so the wait is the configured default.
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

    # Two waits buy two more requests, and the third refusal is raised rather
    # than waited out.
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
