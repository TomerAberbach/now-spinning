import time

import httpx2
import pytest

from now_spinning import __version__
from now_spinning.collection.musicbrainz import MusicBrainzSource
from now_spinning.collection.pacing import Pacer, RateLimit
from now_spinning.collection.source import WorkSourceUnavailable
from now_spinning.config import MusicBrainzConfig
from tests.collection.fakes import NO_THROTTLE
from tests.collection.musicbrainz.fakes import (
    FakeMusicBrainz,
    artist_document,
    release_document,
    unavailable_once,
    work_document,
)


async def test_every_request_names_the_caller_and_asks_for_json() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")])

    source = _source(musicbrainz.transport())
    await source.works_named("Money")

    assert musicbrainz.user_agents == [
        f"NowSpinning/{__version__} ( https://github.com/TomerAberbach/now-spinning )"
    ]


async def test_a_title_is_searched_for_as_a_phrase_under_both_names() -> None:
    musicbrainz = FakeMusicBrainz()

    source = _source(musicbrainz.transport())
    await source.works_named('Say "Hi"')

    assert musicbrainz.queries == ['work:"Say \\"Hi\\"" OR alias:"Say \\"Hi\\""']


async def test_requests_are_spaced_to_stay_inside_the_rate_limit() -> None:
    musicbrainz = FakeMusicBrainz()

    started = time.monotonic()
    source = _source(musicbrainz.transport(), RateLimit(min_request_interval_s=0.05))
    await source.works_named("One")
    await source.works_named("Two")
    await source.works_named("Three")

    assert time.monotonic() - started >= 0.1


async def test_an_unavailable_answer_is_asked_again_after_the_wait() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")])

    source = _source(unavailable_once(musicbrainz))
    search = await source.works_named("Money")

    assert [work.names for work in search.works] == [("Money",)]
    assert musicbrainz.paths == ["/ws/2/work"]


async def test_each_wait_after_a_refusal_doubles_the_last() -> None:
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        return httpx2.Response(503, headers={"Retry-After": "0"})

    transport = httpx2.MockTransport(_always_refuse)
    started = time.monotonic()

    with pytest.raises(WorkSourceUnavailable):
        source = _source(
            transport,
            RateLimit(
                min_request_interval_s=0.0, max_waits=3, default_retry_after_s=0.02
            ),
        )
        await source.works_named("Money")

    # 0.02 + 0.04 + 0.08, and the fourth refusal is raised.
    assert time.monotonic() - started >= 0.14
    assert refusals == 4


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(503)

    transport = httpx2.MockTransport(_always_refuse)

    with pytest.raises(WorkSourceUnavailable):
        source = _source(transport)
        await source.works_named("Money")


async def test_an_unreachable_source_is_unavailable() -> None:
    def _unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable", request=request)

    with pytest.raises(WorkSourceUnavailable):
        await _source(httpx2.MockTransport(_unreachable)).works_named("Money")


async def test_an_artist_is_searched_for_by_name_or_alias() -> None:
    musicbrainz = FakeMusicBrainz(
        artists={"a1": artist_document("a1", "久石譲", aliases=("Joe Hisaishi",))}
    )

    source = _source(musicbrainz.transport())
    artists = await source.artists_named("Joe Hisaishi")

    assert artists == (("久石譲", "Joe Hisaishi"),)
    assert musicbrainz.queries == ['artist:"Joe Hisaishi" OR alias:"Joe Hisaishi"']


async def test_a_search_with_more_works_than_a_page_is_incomplete() -> None:
    musicbrainz = FakeMusicBrainz(works=[work_document("w1", "Money")], count=1753)

    source = _source(musicbrainz.transport())
    search = await source.works_named("Money")

    assert not search.complete
    assert [work.names for work in search.works] == [("Money",)]


async def test_a_release_is_searched_for_by_title_and_a_credit_then_looked_up() -> None:
    musicbrainz = FakeMusicBrainz(
        releases=[
            release_document(
                "r1", "A Symphonic Celebration", tracks=(("Nausicaä", 600_000),)
            )
        ]
    )

    source = _source(musicbrainz.transport())
    [filed_release] = await source.releases_titled(
        "A Symphonic Celebration", "Joe Hisaishi"
    )
    tracks = await source.release_tracks(filed_release.release_id)

    assert musicbrainz.queries == [
        'release:"A Symphonic Celebration" AND artist:"Joe Hisaishi"'
    ]
    assert filed_release.track_count == 1
    assert filed_release.on_vinyl
    assert [(track.title, track.duration_ms) for track in tracks] == [
        ("Nausicaä", 600_000)
    ]
    assert musicbrainz.paths == ["/ws/2/release", "/ws/2/release/r1"]


async def test_a_compilation_is_searched_for_under_various_artists() -> None:
    musicbrainz = FakeMusicBrainz(
        releases=[release_document("r1", "Saturday Night Fever", tracks=())]
    )

    source = _source(musicbrainz.transport())
    await source.releases_titled("Saturday Night Fever", None)

    assert musicbrainz.queries == [
        'release:"Saturday Night Fever" AND artist:"Various Artists"'
    ]


def _source(
    transport: httpx2.MockTransport, rate_limit: RateLimit = NO_THROTTLE
) -> MusicBrainzSource:
    return MusicBrainzSource(
        MusicBrainzConfig(), transport=transport, pacer=Pacer(rate_limit)
    )
