from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from record_keeper.catalog.discogs import _primary_artist
from record_keeper.catalog.release import Release, Track
from record_keeper.config import DiscogsConfig


def _release() -> Release:
    tracks = (
        Track("A1", "A", 1, "Speak to Me", 67000),
        Track("A2", "A", 2, "Breathe (In the Air)", 163000),
        Track("A3", "A", 3, "On the Run", 216000),
        Track("B1", "B", 4, "Money", 382000),
    )
    return Release(
        discogs_id=123456,
        title="The Dark Side of the Moon",
        artist="Pink Floyd",
        tracks=tracks,
    )


def test_primary_artist_strips_discogs_disambiguation_suffix() -> None:
    release = SimpleNamespace(artists=[SimpleNamespace(name="Couch (15)")])

    assert _primary_artist(release) == "Couch"


def test_primary_artist_keeps_non_numeric_parentheticals() -> None:
    release = SimpleNamespace(artists=[SimpleNamespace(name="Sunny Day (Real Estate)")])

    assert _primary_artist(release) == "Sunny Day (Real Estate)"


def test_is_vinyl_accepts_lp_and_rejects_cd() -> None:
    from record_keeper.catalog.discogs import _is_vinyl

    lp = SimpleNamespace(formats=[{"name": "Vinyl", "descriptions": ["LP", "Album"]}])
    cd = SimpleNamespace(formats=[{"name": "CD", "descriptions": ["Album"]}])
    unknown = SimpleNamespace(formats=None)
    assert _is_vinyl(lp)
    assert not _is_vinyl(cd)
    assert not _is_vinyl(unknown)


def _fake_discogs_release(release_id: int, title: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=release_id,
        title=title,
        artists=[SimpleNamespace(name="Artist")],
        tracklist=[],
        images=[],
        formats=[{"name": "Vinyl"}],
    )


def _fake_discogs_user(releases: list[Any]) -> SimpleNamespace:
    items = [SimpleNamespace(release=r) for r in releases]
    return SimpleNamespace(collection_folders=[SimpleNamespace(releases=items)])


def test_fetch_merges_multiple_collections_and_keeps_shared_releases_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from record_keeper.catalog.discogs import fetch_collection
    from record_keeper.config import DiscogsConfig

    shared = _fake_discogs_release(1, "Shared Album")
    users = {
        "tomer": _fake_discogs_user([shared, _fake_discogs_release(2, "Tomer Only")]),
        "partner": _fake_discogs_user(
            [shared, _fake_discogs_release(3, "Partner Only")]
        ),
    }
    fake_client = SimpleNamespace(user=users.__getitem__)

    def _client(user_agent: str, user_token: str) -> SimpleNamespace:
        return fake_client

    fake_module = SimpleNamespace(Client=_client)
    monkeypatch.setitem(sys.modules, "discogs_client", fake_module)

    releases = fetch_collection(DiscogsConfig(usernames=["tomer", "partner"]), "token")

    assert [r.discogs_id for r in releases] == [1, 2, 3]


def _fake_additions_client(
    monkeypatch: pytest.MonkeyPatch,
    listing: list[dict[str, Any]],
    releases: dict[int, Any],
) -> list[int]:
    """A client whose newest-additions page returns ``listing`` and whose
    release lookups resolve from ``releases``, counting the lookups."""
    import sys

    fetched: list[int] = []

    def _release(release_id: int) -> Any:
        fetched.append(release_id)
        return releases[release_id]

    def _get(url: str) -> dict[str, Any]:
        return {"releases": listing}

    fake_client = SimpleNamespace(
        _base_url="https://api.discogs.com",
        identity=lambda: SimpleNamespace(username="tomer"),
        _get=_get,
        release=_release,
    )

    def _client(user_agent: str, user_token: str) -> SimpleNamespace:
        return fake_client

    monkeypatch.setitem(sys.modules, "discogs_client", SimpleNamespace(Client=_client))
    return fetched


def _listed(release_id: int, *, format_name: str = "Vinyl") -> dict[str, Any]:
    return {"basic_information": {"id": release_id, "formats": [{"name": format_name}]}}


def test_additions_fetch_returns_only_releases_not_already_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from record_keeper.catalog.discogs import fetch_new_releases
    from record_keeper.config import DiscogsConfig

    bought_today = 2
    fetched = _fake_additions_client(
        monkeypatch,
        listing=[_listed(bought_today), _listed(1)],
        releases={bought_today: _fake_discogs_release(bought_today, "Bought Today")},
    )

    releases = fetch_new_releases(DiscogsConfig(), "token", known_ids={1})

    assert [r.discogs_id for r in releases] == [bought_today]
    assert fetched == [bought_today]


def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from record_keeper.catalog.discogs import fetch_new_releases
    from record_keeper.config import DiscogsConfig

    fetched = _fake_additions_client(
        monkeypatch, listing=[_listed(2, format_name="CD")], releases={}
    )

    releases = fetch_new_releases(DiscogsConfig(), "token", known_ids={1})

    assert releases == []
    assert fetched == []


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    from record_keeper.catalog.discogs import load_cache, save_cache

    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=["tomer"])

    assert load_cache(path, ttl_hours=24.0, usernames=["tomer"]) is not None
    assert load_cache(path, ttl_hours=24.0, usernames=["tomer", "partner"]) is None


def _unreachable_discogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the live fetch as unreachable; returns the list of attempts made."""
    import record_keeper.catalog.discogs as discogs

    attempts: list[str] = []

    def _fail(config: DiscogsConfig, token: str) -> list[Release]:
        attempts.append(token)
        raise ConnectionError("discogs is down")

    monkeypatch.setattr(discogs, "fetch_collection", _fail)
    return attempts


def test_expired_cache_is_used_when_discogs_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from record_keeper.catalog.discogs import load_or_fetch_collection, save_cache
    from record_keeper.config import DiscogsConfig

    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=[])
    attempts = _unreachable_discogs(monkeypatch)

    collection = load_or_fetch_collection(
        DiscogsConfig(cache_path=path, cache_ttl_hours=0.0), "token"
    )

    assert attempts == ["token"]  # the cache really had expired
    assert [r.discogs_id for r in collection.releases] == [_release().discogs_id]


def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from record_keeper.catalog.discogs import load_or_fetch_collection
    from record_keeper.config import DiscogsConfig

    _unreachable_discogs(monkeypatch)

    with pytest.raises(ConnectionError):
        load_or_fetch_collection(
            DiscogsConfig(cache_path=tmp_path / "missing.json"), "token"
        )


def test_an_unwritable_cache_does_not_stop_a_fetched_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import record_keeper.catalog.discogs as discogs
    from record_keeper.catalog.discogs import load_or_fetch_collection
    from record_keeper.config import DiscogsConfig

    def _fetch(config: DiscogsConfig, token: str) -> list[Release]:
        return [_release()]

    monkeypatch.setattr(discogs, "fetch_collection", _fetch)

    def _die(path: Path, payload: Any, **kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(discogs, "write_json", _die)

    collection = load_or_fetch_collection(
        DiscogsConfig(cache_path=tmp_path / "cache.json"), "token"
    )

    assert [r.discogs_id for r in collection.releases] == [_release().discogs_id]
