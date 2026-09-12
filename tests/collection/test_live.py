"""Keeping the collection current without restarting."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from now_spinning.collection.cache import JsonReleaseStore
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.live import LiveCollection
from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import AsPublished, ReleaseSource
from now_spinning.config import DiscogsConfig

NOW = datetime(2026, 1, 1, tzinfo=UTC)

OWNED = Release(
    discogs_id=1,
    title="Owned",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=200_000),),
)
BOUGHT_LATER = Release(
    discogs_id=2,
    title="Bought Later",
    artist="Artist",
    tracks=(Track(position="A1", title="Two", duration_ms=None),),
)


@pytest.fixture
def config(tmp_path: Path) -> DiscogsConfig:
    return DiscogsConfig(cache_path=tmp_path / "cache.json")


class FakeLibrary(ReleaseSource):
    """A release source answering with what a test set."""

    def __init__(
        self,
        *,
        all_releases: list[Release] | Exception | None = None,
        additions: list[Release] | Exception | None = None,
    ):
        self._all = all_releases
        self._additions = additions
        self.asked_about: list[set[int]] = []

    async def fetch_all(self) -> AsPublished:
        return AsPublished(_answer(self._all))

    async def fetch_added(self, known_ids: set[int]) -> list[Release]:
        self.asked_about.append(known_ids)
        return _answer(self._additions)


def _answer(answer: list[Release] | Exception | None) -> list[Release]:
    if isinstance(answer, Exception):
        raise answer
    return answer or []


def fetcher_over(config: DiscogsConfig, library: FakeLibrary) -> LiveCollection:
    """A one-release collection, fetching more from ``library`` and keeping
    what it fetched in the config's cache file."""
    return LiveCollection(
        [OWNED],
        source=library,
        store=JsonReleaseStore(config.cache_path, config.usernames),
        durations=DurationCache(config.cache_path.parent / "durations.json"),
        config=config,
        wall_clock=lambda: NOW,
    )


def fetcher_fetching(
    config: DiscogsConfig, releases: list[Release] | Exception
) -> LiveCollection:
    return fetcher_over(config, FakeLibrary(all_releases=releases))


async def test_fetch_picks_up_a_release_added_after_startup(
    config: DiscogsConfig,
) -> None:
    fetcher = fetcher_fetching(config, [OWNED, BOUGHT_LATER])

    await fetcher.fetch_once()

    assert [r.discogs_id for r in fetcher.releases] == [1, 2]


async def test_failed_fetch_keeps_the_collection_it_already_had(
    config: DiscogsConfig,
) -> None:
    fetcher = fetcher_fetching(config, ConnectionError("discogs is down"))

    fetched = await fetcher.fetch_once()

    assert not fetched
    assert [r.discogs_id for r in fetcher.releases] == [1]


async def test_fetch_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfig,
) -> None:
    fetcher = fetcher_fetching(config, [OWNED, BOUGHT_LATER])

    await fetcher.fetch_once()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


# -- the targeted pass, for a record bought since startup ----------------------


def fetcher_finding_additions(
    config: DiscogsConfig, additions: list[Release] | Exception
) -> tuple[LiveCollection, list[set[int]]]:
    """A fetcher over a one-release collection whose additions fetch returns
    ``additions``, and the known-id sets it was asked about."""
    library = FakeLibrary(additions=additions)
    return fetcher_over(config, library), library.asked_about


async def test_targeted_pass_appends_a_release_bought_since_startup(
    config: DiscogsConfig,
) -> None:
    fetcher, asked_about = fetcher_finding_additions(config, [BOUGHT_LATER])

    await fetcher.fetch_additions()

    assert [r.discogs_id for r in fetcher.releases] == [1, 2]
    assert asked_about == [{OWNED.discogs_id}]


async def test_targeted_pass_leaves_the_collection_alone_when_nothing_is_new(
    config: DiscogsConfig,
) -> None:
    fetcher, _ = fetcher_finding_additions(config, [])

    added = await fetcher.fetch_additions()

    assert not added
    assert [r.discogs_id for r in fetcher.releases] == [1]


async def test_failed_targeted_pass_keeps_the_collection_it_already_had(
    config: DiscogsConfig,
) -> None:
    fetcher, _ = fetcher_finding_additions(config, ConnectionError("discogs is down"))

    added = await fetcher.fetch_additions()

    assert not added
    assert [r.discogs_id for r in fetcher.releases] == [1]


async def test_targeted_pass_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfig,
) -> None:
    fetcher, _ = fetcher_finding_additions(config, [BOUGHT_LATER])

    await fetcher.fetch_additions()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("fetch_pass", "additions"),
    [("fetch_once", [OWNED, BOUGHT_LATER]), ("fetch_additions", [BOUGHT_LATER])],
)
async def test_a_swapped_collection_announces_a_new_generation(
    config: DiscogsConfig,
    fetch_pass: str,
    additions: list[Release],
) -> None:
    fetcher = fetcher_over(
        config, FakeLibrary(all_releases=additions, additions=additions)
    )
    before = fetcher.generation

    await getattr(fetcher, fetch_pass)()

    assert fetcher.generation != before


def test_a_request_is_refused_while_nothing_is_fetching(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 0.0
    fetcher, _ = fetcher_finding_additions(config, [])

    # Never entered, so no worker will service the request. Saying yes would
    # have the caller hold an identification for a fetch nobody makes.
    assert fetcher.request_additions() is None


async def test_a_second_request_within_the_interval_is_refused(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 3600.0
    fetcher, _ = fetcher_finding_additions(config, [])

    async with fetcher:
        first = fetcher.request_additions()
        second = fetcher.request_additions()

    assert first is not None
    assert second is None


async def test_a_request_is_allowed_again_once_the_interval_has_passed(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 0.0
    fetcher, _ = fetcher_finding_additions(config, [])

    async with fetcher:
        fetcher.request_additions()

        assert fetcher.request_additions() is not None


def test_a_failed_pass_retries_well_inside_the_ttl(config: DiscogsConfig) -> None:
    config.cache_ttl_hours = 24.0
    fetcher = fetcher_fetching(config, ConnectionError("discogs is down"))

    # A nightly network blip clears in minutes; treating it as "nothing
    # changed today" costs a day of a stale collection for no reason.
    assert fetcher.next_full_delay(succeeded=True) == 24 * 3600.0
    assert fetcher.next_full_delay(succeeded=False) <= 3600.0


def test_a_ttl_shorter_than_the_retry_is_not_made_less_frequent(
    config: DiscogsConfig,
) -> None:
    config.cache_ttl_hours = 0.05  # 3 minutes
    fetcher = fetcher_fetching(config, [])

    assert fetcher.next_full_delay(succeeded=False) == pytest.approx(180.0)
