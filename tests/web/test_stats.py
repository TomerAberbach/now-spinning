import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.places import place_cache_path
from now_spinning.collection.release import Company, Personnel, Release, Track
from now_spinning.history.lines import write_listen, write_playback
from tests.collection.fakes import fetched
from tests.fakes import history_listen, history_playback
from tests.web.clients import client_of

NOW = datetime.now(UTC)
TODAY = NOW.astimezone().date()
FORTY_DAYS_AGO = TODAY - timedelta(40)
BEGAN = (NOW - timedelta(days=400, minutes=30)).astimezone().date()
EVANS = (Personnel("Bill Evans", "Piano"),)
BLUE = Release(
    1,
    "Kind of Blue",
    "Miles Davis",
    (Track("A1", "So What", personnel=EVANS),),
    genres=("Jazz",),
    original_year=1959,
    companies=(Company(7, "30th Street Studio", "Recorded At"),),
)
DEBBY = Release(
    2,
    "Waltz for Debby",
    "Bill Evans",
    (Track("A1", "My Foolish Heart", personnel=EVANS),),
    genres=("Jazz",),
    original_year=1962,
)
DISCO = Release(3, "Saturday Night Fever", None, original_year=1977)


async def test_the_stats_count_what_was_listened_to_in_the_range(
    tmp_path: Path,
) -> None:
    play(tmp_path, BLUE, days_ago=40)
    play(tmp_path, BLUE, days_ago=2)
    play(tmp_path, DISCO, days_ago=1)

    stats = (await range_of(tmp_path, first=f"{TODAY - timedelta(10)}")).json()["stats"]

    assert [(one["title"], one["plays"]) for one in stats["releases"]] == [
        ("Kind of Blue", 1),
        ("Saturday Night Fever", 1),
        ("Waltz for Debby", 0),
    ]
    assert sum(stats["day_seconds"]) == pytest.approx(2 * 20 * 60)
    assert sum(stats["hour_seconds"]) == pytest.approx(2 * 20 * 60)
    assert [one["decade"] for one in stats["decades"]] == [1950, 1960, 1970]
    assert [one["genre"] for one in stats["genres"]] == ["Jazz"]


@pytest.mark.parametrize(
    ("params", "first", "last"),
    [
        ({}, TODAY - timedelta(364), TODAY),
        ({"days": "30"}, TODAY - timedelta(29), TODAY),
        ({"days": "all"}, BEGAN, TODAY),
        ({"days": "1000000000"}, BEGAN, TODAY),
        ({"first": f"{FORTY_DAYS_AGO}"}, FORTY_DAYS_AGO, TODAY),
        ({"first": f"{FORTY_DAYS_AGO}", "days": "30"}, FORTY_DAYS_AGO, TODAY),
        (
            {"last": f"{FORTY_DAYS_AGO}", "days": "2"},
            FORTY_DAYS_AGO - timedelta(1),
            FORTY_DAYS_AGO,
        ),
    ],
)
async def test_a_range_is_the_last_year_unless_other_days_are_asked_for(
    tmp_path: Path, params: dict[str, str], first: date, last: date
) -> None:
    play(tmp_path, BLUE, days_ago=400)

    stats = (await range_of(tmp_path, **params)).json()["stats"]

    assert (stats["first"], stats["last"]) == (f"{first}", f"{last}")


async def test_a_range_is_cut_to_the_days_the_history_covers(tmp_path: Path) -> None:
    play(tmp_path, BLUE, days_ago=2)

    stats = (await range_of(tmp_path, first="1900-01-01", last="2999-01-01")).json()

    assert len(stats["stats"]["day_seconds"]) == 3


@pytest.mark.parametrize(
    "params",
    [
        {"first": "soon"},
        {"first": "2026-02-01", "last": "2026-01-01"},
        {"days": "soon"},
        {"days": "0"},
        {"mood": "sad"},
    ],
)
async def test_a_range_of_no_days_is_refused(
    tmp_path: Path, params: dict[str, str]
) -> None:
    play(tmp_path, BLUE, days_ago=1)

    assert (await range_of(tmp_path, **params)).status_code == 400


@pytest.mark.parametrize(
    ("first", "last"), [("2000-01-01", "2000-02-01"), ("2990-01-01", "2990-02-01")]
)
async def test_a_range_outside_the_history_is_its_nearest_day(
    tmp_path: Path, first: str, last: str
) -> None:
    play(tmp_path, BLUE, days_ago=2)

    response = await range_of(tmp_path, first=first, last=last)

    assert len(response.json()["stats"]["day_seconds"]) == 1


async def test_a_history_begun_by_a_clock_ahead_is_counted_from_today(
    tmp_path: Path,
) -> None:
    play(tmp_path, BLUE, days_ago=-3)

    response = await range_of(tmp_path)

    assert len(response.json()["stats"]["day_seconds"]) == 1


async def test_there_are_no_stats_of_an_empty_history(tmp_path: Path) -> None:
    assert (await range_of(tmp_path)).json() == {"stats": None}


async def test_the_connections_are_the_names_on_more_than_one_record(
    tmp_path: Path,
) -> None:
    answer = (await got(tmp_path, "/api/stats/connections")).json()

    [credit] = answer["credits"]
    assert credit["name"] == "Bill Evans"
    assert [answer["releases"][at]["title"] for at in credit["indexes"]] == [
        "Kind of Blue",
        "Waltz for Debby",
    ]


async def test_the_origins_are_those_with_a_place_known(tmp_path: Path) -> None:
    place_cache_path(tmp_path).write_text(
        json.dumps({"7": {"latitude": 40.7, "longitude": -74.0}}), encoding="utf-8"
    )

    answer = (await got(tmp_path, "/api/stats/origins")).json()

    [release] = answer["releases"]
    assert release["title"] == "Kind of Blue"
    assert release["origins"] == [
        {
            "company": "30th Street Studio",
            "stages": ["recorded"],
            "place": {"latitude": 40.7, "longitude": -74.0},
        }
    ]


async def test_there_are_no_traces_where_the_levels_are_off(tmp_path: Path) -> None:
    assert (await got(tmp_path, "/api/stats/traces")).json() == {"traces": []}


def play(directory: Path, release: Release, *, days_ago: int) -> None:
    began = NOW - timedelta(days=days_ago, minutes=30)
    ended = began + timedelta(minutes=20)
    history = directory / "history"
    write_listen(history, history_listen(release.info(), began, ended))
    write_playback(history, history_playback(release.info(), began, ended))


async def range_of(directory: Path, **params: str) -> httpx2.Response:
    return await got(directory, "/api/stats", **params)


async def got(directory: Path, path: str, **params: str) -> httpx2.Response:
    releases = fetched(BLUE, DEBBY, DISCO)
    JsonReleaseCache(release_cache_path(directory), []).save(releases)
    config: dict[str, Any] = {
        "cache_dir": directory,
        "history": {"enabled": True, "dir": directory / "history"},
    }
    async with client_of(**config) as http:
        return await http.get(path, params=params)
