"""Keeping the in-memory collection current without restarting."""

from pathlib import Path

import pytest

import record_keeper.catalog.refresh as refresh
from record_keeper.catalog.collection import InMemoryCollection
from record_keeper.catalog.discogs import save_cache
from record_keeper.catalog.refresh import RefreshingCollection
from record_keeper.catalog.release import Release, Track
from record_keeper.catalog.source import ReleaseSource
from record_keeper.config import DiscogsConfig

OWNED = Release(
    discogs_id=1,
    title="Owned",
    artist="Artist",
    tracks=(Track(position="A1", index=1, title="One", duration_ms=200_000),),
)
BOUGHT_LATER = Release(
    discogs_id=2,
    title="Bought Later",
    artist="Artist",
    tracks=(Track(position="A1", index=1, title="Two", duration_ms=None),),
)


@pytest.fixture
def config(tmp_path: Path) -> DiscogsConfig:
    return DiscogsConfig(cache_path=tmp_path / "cache.json")


class FakeLibrary(ReleaseSource):
    """A release source answering with what a test set, and a real cache write."""

    def __init__(
        self,
        config: DiscogsConfig,
        *,
        all_releases: list[Release] | Exception | None = None,
        additions: list[Release] | Exception | None = None,
    ):
        self._config = config
        self._all = all_releases
        self._additions = additions
        self.asked_about: list[set[int]] = []

    def fetch_all(self) -> list[Release]:
        return _answer(self._all)

    def fetch_added(self, known_ids: set[int]) -> list[Release]:
        self.asked_about.append(known_ids)
        return _answer(self._additions)

    def save(self, releases: list[Release]) -> None:
        save_cache(self._config.cache_path, releases, self._config.usernames)


def _answer(answer: list[Release] | Exception | None) -> list[Release]:
    if isinstance(answer, Exception):
        raise answer
    return answer or []


def refresher_over(config: DiscogsConfig, library: FakeLibrary) -> RefreshingCollection:
    """A refresher over a one-release collection, fetching from ``library``."""
    return RefreshingCollection(InMemoryCollection([OWNED]), library, config)


def refresher_fetching(
    config: DiscogsConfig, releases: list[Release] | Exception
) -> RefreshingCollection:
    return refresher_over(config, FakeLibrary(config, all_releases=releases))


async def test_refresh_picks_up_a_release_added_after_startup(
    config: DiscogsConfig,
) -> None:
    refresher = refresher_fetching(config, [OWNED, BOUGHT_LATER])

    await refresher.refresh_once()

    assert [r.discogs_id for r in refresher.releases] == [1, 2]


async def test_failed_refresh_keeps_the_collection_it_already_had(
    config: DiscogsConfig,
) -> None:
    refresher = refresher_fetching(config, ConnectionError("discogs is down"))

    refreshed = await refresher.refresh_once()

    assert not refreshed
    assert [r.discogs_id for r in refresher.releases] == [1]


async def test_refresh_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfig,
) -> None:
    refresher = refresher_fetching(config, [OWNED, BOUGHT_LATER])

    await refresher.refresh_once()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


# -- the targeted pass, for a record bought since startup ----------------------


def refresher_finding_additions(
    config: DiscogsConfig, additions: list[Release] | Exception
) -> tuple[RefreshingCollection, list[set[int]]]:
    """A refresher over a one-release collection whose additions fetch returns
    ``additions``, and the known-id sets it was asked about."""
    library = FakeLibrary(config, additions=additions)
    return refresher_over(config, library), library.asked_about


async def test_targeted_pass_appends_a_release_bought_since_startup(
    config: DiscogsConfig,
) -> None:
    refresher, asked_about = refresher_finding_additions(config, [BOUGHT_LATER])

    await refresher.refresh_additions()

    assert [r.discogs_id for r in refresher.releases] == [1, 2]
    assert asked_about == [{OWNED.discogs_id}]


async def test_targeted_pass_leaves_the_collection_alone_when_nothing_is_new(
    config: DiscogsConfig,
) -> None:
    refresher, _ = refresher_finding_additions(config, [])

    added = await refresher.refresh_additions()

    assert not added
    assert [r.discogs_id for r in refresher.releases] == [1]


async def test_failed_targeted_pass_keeps_the_collection_it_already_had(
    config: DiscogsConfig,
) -> None:
    refresher, _ = refresher_finding_additions(
        config, ConnectionError("discogs is down")
    )

    added = await refresher.refresh_additions()

    assert not added
    assert [r.discogs_id for r in refresher.releases] == [1]


async def test_targeted_pass_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfig,
) -> None:
    refresher, _ = refresher_finding_additions(config, [BOUGHT_LATER])

    await refresher.refresh_additions()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("refresh_pass", "additions"),
    [("refresh_once", [OWNED, BOUGHT_LATER]), ("refresh_additions", [BOUGHT_LATER])],
)
async def test_a_swapped_collection_announces_a_new_generation(
    config: DiscogsConfig,
    refresh_pass: str,
    additions: list[Release],
) -> None:
    refresher = refresher_over(
        config, FakeLibrary(config, all_releases=additions, additions=additions)
    )
    before = refresher.generation

    await getattr(refresher, refresh_pass)()

    assert refresher.generation != before


def test_a_request_is_refused_while_nothing_is_refreshing(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 0.0
    refresher, _ = refresher_finding_additions(config, [])

    # Never entered, so no worker will service the request. Saying yes would
    # have the caller hold an identification for a fetch nobody makes.
    assert refresher.request_additions() is None


async def test_a_second_request_within_the_interval_is_refused(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 3600.0
    refresher, _ = refresher_finding_additions(config, [])

    async with refresher:
        first = refresher.request_additions()
        second = refresher.request_additions()

    assert first is not None
    assert second is None


async def test_a_request_is_allowed_again_once_the_interval_has_passed(
    config: DiscogsConfig,
) -> None:
    config.min_additions_interval_s = 0.0
    refresher, _ = refresher_finding_additions(config, [])

    async with refresher:
        refresher.request_additions()

        assert refresher.request_additions() is not None


def test_a_failed_pass_retries_well_inside_the_ttl(config: DiscogsConfig) -> None:
    config.cache_ttl_hours = 24.0
    refresher = refresher_fetching(config, ConnectionError("discogs is down"))

    # A nightly network blip clears in minutes; treating it as "nothing
    # changed today" costs a day of a stale collection for no reason.
    assert refresher.next_full_delay(succeeded=False) == refresh._RETRY_AFTER_FAILURE_S
    assert refresher.next_full_delay(succeeded=True) == 24 * 3600.0


def test_a_ttl_shorter_than_the_retry_is_not_made_less_frequent(
    config: DiscogsConfig,
) -> None:
    config.cache_ttl_hours = 0.05  # 3 minutes
    refresher = refresher_fetching(config, [])

    assert refresher.next_full_delay(succeeded=False) == pytest.approx(180.0)
