import time

import httpx2
import pytest

from now_spinning.collection.musicbrainz import MusicBrainzSource, RateLimit
from now_spinning.collection.source import WorkSourceUnavailable
from now_spinning.config import MusicBrainzConfig
from tests.collection.musicbrainz.fakes import (
    NO_THROTTLE,
    FakeMusicBrainz,
    artist_document,
    release_document,
    unavailable_once,
    work_document,
)


def _source(
    client: httpx2.AsyncClient, rate_limit: RateLimit = NO_THROTTLE
) -> MusicBrainzSource:
    return MusicBrainzSource(MusicBrainzConfig(), client=client, rate_limit=rate_limit)


async def test_every_request_names_the_caller_and_asks_for_json() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")])

    async with _source(musicbrainz.client()).opened() as lookup:
        await lookup.works_named("Money")

    assert musicbrainz.user_agents == [
        "NowSpinning/0.1.0 ( https://github.com/TomerAberbach/now-spinning )"
    ]


async def test_a_title_is_searched_for_as_a_phrase_under_both_names() -> None:
    musicbrainz = FakeMusicBrainz()

    async with _source(musicbrainz.client()).opened() as lookup:
        await lookup.works_named('Say "Hi"')

    assert musicbrainz.queries == ['work:"Say \\"Hi\\"" OR alias:"Say \\"Hi\\""']


async def test_requests_are_spaced_to_stay_inside_the_rate_limit() -> None:
    musicbrainz = FakeMusicBrainz()

    started = time.monotonic()
    async with _source(
        musicbrainz.client(), RateLimit(min_request_interval_s=0.05)
    ).opened() as lookup:
        await lookup.works_named("One")
        await lookup.works_named("Two")
        await lookup.works_named("Three")

    assert time.monotonic() - started >= 0.1


async def test_an_unavailable_answer_is_asked_again_after_the_wait() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")])

    async with _source(unavailable_once(musicbrainz)).opened() as lookup:
        search = await lookup.works_named("Money")

    assert [work.work_id for work in search.works] == ["w1"]
    assert musicbrainz.paths == ["/ws/2/work"]


async def test_each_wait_after_a_refusal_doubles_the_last() -> None:
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        return httpx2.Response(503, headers={"Retry-After": "0"})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))
    started = time.monotonic()

    with pytest.raises(WorkSourceUnavailable):
        async with _source(
            client,
            RateLimit(
                min_request_interval_s=0.0, max_waits=3, default_retry_after_s=0.02
            ),
        ).opened() as lookup:
            await lookup.works_named("Money")

    # 0.02 + 0.04 + 0.08, and the fourth refusal is raised.
    assert time.monotonic() - started >= 0.14
    assert refusals == 4


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(503)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(WorkSourceUnavailable):
        async with _source(client).opened() as lookup:
            await lookup.works_named("Money")


async def test_an_artist_is_searched_for_by_name_or_alias() -> None:
    musicbrainz = FakeMusicBrainz(
        artists={"a1": artist_document("a1", "久石譲", aliases=("Joe Hisaishi",))}
    )

    async with _source(musicbrainz.client()).opened() as lookup:
        artists = await lookup.artists_named("Joe Hisaishi")

    assert artists == (("久石譲", "Joe Hisaishi"),)
    assert musicbrainz.queries == ['artist:"Joe Hisaishi" OR alias:"Joe Hisaishi"']


async def test_a_search_with_more_works_than_a_page_is_incomplete() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")], count=1753)

    async with _source(musicbrainz.client()).opened() as lookup:
        search = await lookup.works_named("Money")

    assert not search.complete
    assert [work.work_id for work in search.works] == ["w1"]


async def test_a_release_is_searched_for_by_title_and_a_credit_then_fetched() -> None:
    musicbrainz = FakeMusicBrainz(
        releases=[
            release_document(
                "r1", "A Symphonic Celebration", tracks=(("Nausicaä", 600_000),)
            )
        ]
    )

    async with _source(musicbrainz.client()).opened() as lookup:
        [listing] = await lookup.releases_titled(
            "A Symphonic Celebration", "Joe Hisaishi"
        )
        tracks = await lookup.release_tracks(listing.release_id)

    assert musicbrainz.queries == [
        'release:"A Symphonic Celebration" AND artist:"Joe Hisaishi"'
    ]
    assert listing.track_count == 1
    assert listing.on_vinyl
    assert [(track.title, track.length_ms) for track in tracks] == [
        ("Nausicaä", 600_000)
    ]
    assert musicbrainz.paths == ["/ws/2/release", "/ws/2/release/r1"]
