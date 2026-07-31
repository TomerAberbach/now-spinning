"""Keeping the in-memory collection current without restarting."""

from pathlib import Path

import pytest

import record_keeper.catalog.refresh as refresh
from record_keeper.catalog.discogs import Collection
from record_keeper.catalog.durations import DurationCache
from record_keeper.catalog.refresh import CollectionRefresher
from record_keeper.config import DiscogsConfig
from record_keeper.models import Release, Track

OWNED = Release(
    discogs_id=1,
    title="Owned",
    artist="Artist",
    tracks=(Track(position="A1", side="A", index=1, title="One", duration_ms=200_000),),
)
BOUGHT_LATER = Release(
    discogs_id=2,
    title="Bought Later",
    artist="Artist",
    tracks=(Track(position="A1", side="A", index=1, title="Two", duration_ms=None),),
)


@pytest.fixture
def config(tmp_path: Path) -> DiscogsConfig:
    return DiscogsConfig(cache_path=tmp_path / "cache.json")


def refresher_fetching(
    monkeypatch: pytest.MonkeyPatch,
    config: DiscogsConfig,
    releases: list[Release] | Exception,
    durations: DurationCache | None = None,
) -> tuple[CollectionRefresher, Collection]:
    """A refresher over a one-release collection, whose fetch returns
    ``releases`` (or raises, if ``releases`` is an exception)."""

    def _fetch(_config: DiscogsConfig, _token: str) -> list[Release]:
        if isinstance(releases, Exception):
            raise releases
        return releases

    monkeypatch.setattr(refresh, "fetch_collection", _fetch)
    collection = Collection([OWNED])
    return CollectionRefresher(collection, config, "token", durations), collection


async def test_refresh_picks_up_a_release_added_after_startup(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, collection = refresher_fetching(
        monkeypatch, config, [OWNED, BOUGHT_LATER]
    )

    await refresher.refresh_once()

    assert [r.discogs_id for r in collection.releases] == [1, 2]


async def test_failed_refresh_keeps_the_collection_it_already_had(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, collection = refresher_fetching(
        monkeypatch, config, ConnectionError("discogs is down")
    )

    refreshed = await refresher.refresh_once()

    assert not refreshed
    assert [r.discogs_id for r in collection.releases] == [1]


async def test_refresh_applies_durations_observed_during_this_run(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig, tmp_path: Path
) -> None:
    durations = DurationCache(tmp_path / "durations.json")
    durations.record(BOUGHT_LATER.discogs_id, "A1", 190_000)
    refresher, collection = refresher_fetching(
        monkeypatch, config, [BOUGHT_LATER], durations
    )

    await refresher.refresh_once()

    assert collection.releases[0].tracks[0].duration_ms == 190_000


async def test_refresh_rewrites_the_cache_for_the_next_startup(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, _ = refresher_fetching(monkeypatch, config, [OWNED, BOUGHT_LATER])

    await refresher.refresh_once()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


# -- the targeted pass, for a record bought since startup ----------------------


def refresher_finding_additions(
    monkeypatch: pytest.MonkeyPatch,
    config: DiscogsConfig,
    additions: list[Release] | Exception,
    durations: DurationCache | None = None,
) -> tuple[CollectionRefresher, Collection, list[set[int]]]:
    """A refresher over a one-release collection whose additions fetch
    returns ``additions`` (or raises, if it is an exception), recording the
    ids it was told were already known."""
    asked_about: list[set[int]] = []

    def _fetch_new(
        _config: DiscogsConfig, _token: str, known_ids: set[int]
    ) -> list[Release]:
        asked_about.append(known_ids)
        if isinstance(additions, Exception):
            raise additions
        return additions

    monkeypatch.setattr(refresh, "fetch_new_releases", _fetch_new)
    collection = Collection([OWNED])
    refresher = CollectionRefresher(collection, config, "token", durations)
    return refresher, collection, asked_about


async def test_targeted_pass_appends_a_release_bought_since_startup(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, collection, asked_about = refresher_finding_additions(
        monkeypatch, config, [BOUGHT_LATER]
    )

    await refresher.refresh_additions()

    assert [r.discogs_id for r in collection.releases] == [1, 2]
    assert asked_about == [{OWNED.discogs_id}]


async def test_targeted_pass_leaves_the_collection_alone_when_nothing_is_new(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, collection, _ = refresher_finding_additions(monkeypatch, config, [])

    added = await refresher.refresh_additions()

    assert not added
    assert [r.discogs_id for r in collection.releases] == [1]


async def test_failed_targeted_pass_keeps_the_collection_it_already_had(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, collection, _ = refresher_finding_additions(
        monkeypatch, config, ConnectionError("discogs is down")
    )

    added = await refresher.refresh_additions()

    assert not added
    assert [r.discogs_id for r in collection.releases] == [1]


async def test_targeted_pass_applies_durations_observed_during_this_run(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig, tmp_path: Path
) -> None:
    durations = DurationCache(tmp_path / "durations.json")
    durations.record(BOUGHT_LATER.discogs_id, "A1", 190_000)
    refresher, collection, _ = refresher_finding_additions(
        monkeypatch, config, [BOUGHT_LATER], durations
    )

    await refresher.refresh_additions()

    assert collection.releases[1].tracks[0].duration_ms == 190_000


async def test_targeted_pass_rewrites_the_cache_for_the_next_startup(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    refresher, _, _ = refresher_finding_additions(monkeypatch, config, [BOUGHT_LATER])

    await refresher.refresh_additions()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("refresh_pass", "additions"),
    [("refresh_once", [OWNED, BOUGHT_LATER]), ("refresh_additions", [BOUGHT_LATER])],
)
async def test_a_swapped_collection_announces_a_new_generation(
    monkeypatch: pytest.MonkeyPatch,
    config: DiscogsConfig,
    refresh_pass: str,
    additions: list[Release],
) -> None:
    refresher, _ = refresher_fetching(monkeypatch, config, additions)

    def _fetch_new(*_: object) -> list[Release]:
        return additions

    monkeypatch.setattr(refresh, "fetch_new_releases", _fetch_new)
    before = refresher.generation

    await getattr(refresher, refresh_pass)()

    assert refresher.generation != before


def test_a_second_request_within_the_interval_is_refused(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    config.additions_min_interval_s = 3600.0
    refresher, _ = refresher_fetching(monkeypatch, config, [])

    first = refresher.request_additions()
    second = refresher.request_additions()

    assert first
    assert not second


def test_a_request_is_allowed_again_once_the_interval_has_passed(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    config.additions_min_interval_s = 0.0
    refresher, _ = refresher_fetching(monkeypatch, config, [])

    refresher.request_additions()

    assert refresher.request_additions()


def test_a_failed_pass_retries_well_inside_the_ttl(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    config.cache_ttl_hours = 24.0
    refresher, _ = refresher_fetching(
        monkeypatch, config, ConnectionError("discogs is down")
    )

    # A nightly network blip clears in minutes; treating it as "nothing
    # changed today" costs a day of a stale collection for no reason.
    assert refresher.next_full_delay(succeeded=False) == refresh._RETRY_AFTER_FAILURE_S
    assert refresher.next_full_delay(succeeded=True) == 24 * 3600.0


def test_a_ttl_shorter_than_the_retry_is_not_made_less_frequent(
    monkeypatch: pytest.MonkeyPatch, config: DiscogsConfig
) -> None:
    config.cache_ttl_hours = 0.05  # 3 minutes
    refresher, _ = refresher_fetching(monkeypatch, config, [])

    assert refresher.next_full_delay(succeeded=False) == pytest.approx(180.0)
