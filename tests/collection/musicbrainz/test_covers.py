from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest

from now_spinning.collection.musicbrainz import MusicBrainzCovers
from now_spinning.collection.pacing import Pacer
from now_spinning.collection.release import Release
from now_spinning.collection.source import FoundCover, WorkSourceUnavailable
from now_spinning.config import MusicBrainzConfig
from tests.collection.fakes import NO_THROTTLE

RELEASE = Release(
    discogs_id=11,
    title="Spirit of Eden",
    artist="Talk Talk",
    master_id=22,
    barcodes=("077779175624",),
)
RELEASE_URL = "https://www.discogs.com/release/11"
MASTER_URL = "https://www.discogs.com/master/22"
FRONT = b"\xff\xd8 a front cover"


class FakeCoverServices:
    """MusicBrainz's URL lookups and release group search, and the Cover Art
    Archive's front covers, each answering from what the test files."""

    def __init__(
        self,
        *,
        links: dict[str, list[tuple[str, str]]] | None = None,
        found_groups: list[tuple[str, int]] | None = None,
        found_releases: list[tuple[str, int]] | None = None,
        fronts: dict[str, bytes] | None = None,
    ):
        """``links`` maps a Discogs URL to (target type, MBID) pairs,
        ``found_groups`` and ``found_releases`` are each search's (MBID,
        score) pairs, and ``fronts``
        maps an archive path such as ``release/m1`` to its image."""
        self._links = links or {}
        self._found_groups = found_groups or []
        self._found_releases = found_releases or []
        self.queries: list[str] = []
        self._fronts = fronts or {}
        self.requested: list[str] = []

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self._answer)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        url = urlparse(str(request.url))
        params = {key: values[0] for key, values in parse_qs(url.query).items()}
        if url.hostname == "coverartarchive.org":
            path = url.path.removeprefix("/").removesuffix("/front-1200")
            self.requested.append(f"archive:{path}")
            front = self._fronts.get(path)
            return (
                httpx2.Response(200, content=front) if front else httpx2.Response(404)
            )
        if url.path == "/ws/2/url":
            self.requested.append(f"url:{params['resource']}")
            return self._linked(params["resource"])
        self.queries.append(params["query"])
        if url.path == "/ws/2/release":
            self.requested.append("search:release")
            return _search_answer("releases", self._found_releases)
        self.requested.append("search:release-group")
        return _search_answer("release-groups", self._found_groups)

    def _linked(self, resource: str) -> httpx2.Response:
        if resource not in self._links:
            return httpx2.Response(404, json={"error": "Not Found"})
        relations: list[dict[str, Any]] = [
            {"type": "discogs", target: {"id": mbid}}
            for target, mbid in self._links[resource]
        ]
        return httpx2.Response(200, json={"resource": resource, "relations": relations})


def _search_answer(key: str, found: list[tuple[str, int]]) -> httpx2.Response:
    return httpx2.Response(
        200, json={key: [{"id": mbid, "score": score} for mbid, score in found]}
    )


async def test_the_pressing_linked_to_the_release_supplies_its_front() -> None:
    services = FakeCoverServices(
        links={RELEASE_URL: [("release", "r1")]}, fronts={"release/r1": FRONT}
    )

    found = await _covers(services).front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="release")


async def test_a_pressing_filed_under_the_barcode_stands_in_for_an_unlinked_one() -> (
    None
):
    services = FakeCoverServices(
        found_releases=[("r-other", 60), ("r1", 100)],
        fronts={"release/r1": FRONT, "release/r-other": b"x"},
    )

    found = await _covers(services).front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="barcode")


async def test_a_barcode_is_asked_in_its_twelve_and_thirteen_digit_forms() -> None:
    services = FakeCoverServices()

    await _covers(services).front_cover(RELEASE)

    assert "barcode:(077779175624 OR 77779175624 OR 0077779175624)" in (
        services.queries
    )


async def test_the_pressings_own_front_comes_before_its_albums() -> None:
    services = FakeCoverServices(
        links={
            RELEASE_URL: [("release", "r1")],
            MASTER_URL: [("release_group", "g1")],
        },
        fronts={"release/r1": FRONT, "release-group/g1": b"another edition"},
    )

    found = await _covers(services).front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="release")


async def test_the_album_linked_to_the_master_supplies_its_front() -> None:
    services = FakeCoverServices(
        links={MASTER_URL: [("release_group", "g1")]},
        fronts={"release-group/g1": FRONT},
    )

    found = await _covers(services).front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="master")


async def test_an_exact_search_stands_in_where_no_master_links_to_discogs() -> None:
    services = FakeCoverServices(
        found_groups=[("g-namesake", 80), ("g1", 100)],
        fronts={"release-group/g1": FRONT, "release-group/g-namesake": b"x"},
    )

    found = await _covers(services).front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="search")


async def test_a_front_the_file_host_no_longer_serves_passes_to_the_next() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "coverartarchive.org" and "r1" in request.url.path:
            return httpx2.Response(
                307, headers={"Location": "https://archive.org/download/r1.jpg"}
            )
        if request.url.host == "archive.org":
            return httpx2.Response(503)
        return services.transport().handle_request(request)

    services = FakeCoverServices(
        links={RELEASE_URL: [("release", "r1"), ("release", "r2")]},
        fronts={"release/r2": FRONT},
    )
    covers = _covers_over(httpx2.MockTransport(answer))

    found = await covers.front_cover(RELEASE)

    assert found == FoundCover(FRONT, via="release")


async def test_a_front_the_file_host_cannot_serve_is_not_taken_for_none() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "coverartarchive.org":
            return httpx2.Response(503)
        return services.transport().handle_request(request)

    services = FakeCoverServices(links={RELEASE_URL: [("release", "r1")]})
    covers = _covers_over(httpx2.MockTransport(answer))

    with pytest.raises(WorkSourceUnavailable):
        await covers.front_cover(RELEASE)


async def test_lookups_stop_at_the_first_front_found() -> None:
    services = FakeCoverServices(
        links={RELEASE_URL: [("release", "r1")]}, fronts={"release/r1": FRONT}
    )

    await _covers(services).front_cover(RELEASE)

    assert services.requested == [f"url:{RELEASE_URL}", "archive:release/r1"]


async def test_an_unreachable_service_raises_rather_than_finding_nothing() -> None:
    def unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("down", request=request)

    covers = _covers_over(httpx2.MockTransport(unreachable))

    with pytest.raises(WorkSourceUnavailable):
        await covers.front_cover(RELEASE)


def _covers(services: FakeCoverServices) -> MusicBrainzCovers:
    return _covers_over(services.transport())


def _covers_over(transport: httpx2.MockTransport) -> MusicBrainzCovers:
    return MusicBrainzCovers(
        MusicBrainzConfig(), transport=transport, pacer=Pacer(NO_THROTTLE)
    )
