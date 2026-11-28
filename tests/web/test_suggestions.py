from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.release import Release, Track
from now_spinning.history.lines import (
    write_listen,
    write_playback,
    write_suggestion,
)
from tests.collection.fakes import fetched
from tests.fakes import history_listen, history_playback
from tests.web.clients import client_of

BEBOP = Release(
    1,
    "Bird and Diz",
    "Charlie Parker",
    (Track("A1", "Bloomdido", 10 * 60_000), Track("B1", "Mohawk", 15 * 60_000)),
    genres=("Jazz",),
    styles=("Bop",),
)
DISCO = Release(
    2,
    "Saturday Night Fever",
    None,
    (Track("A1", "Stayin' Alive", 75 * 60_000),),
    genres=("Electronic",),
    styles=("Disco",),
)
UNTIMED = Release(3, "Big Talk", "Big Talk", (Track("A1", "Katzenjammer"),))


@pytest.mark.parametrize(
    ("params", "discogs_ids"),
    [
        ({}, {1, 2, 3}),
        ({"tag": "Jazz"}, {1}),
        ({"tag": "Disco"}, {2}),
        ({"tag": "Polka"}, set[int]()),
        ({"minutes": "25"}, {1}),
        ({"minutes": "24"}, set[int]()),
        ({"side_minutes": "15"}, {1}),
        ({"side_minutes": "9"}, set[int]()),
        ({"minutes": "25", "unknown": "true"}, {1, 3}),
        ({"after": "1"}, {2, 3}),
        ({"this_hour": "true"}, {1, 2, 3}),
    ],
)
async def test_the_suggestions_are_the_records_that_fit_the_choices(
    tmp_path: Path, params: dict[str, str], discogs_ids: set[int]
) -> None:
    answer = (await requested(tmp_path, params)).json()

    assert {one["discogs_id"] for one in answer["suggestions"]} == discogs_ids


async def test_a_suggestion_answers_its_duration_and_what_it_shares(
    tmp_path: Path,
) -> None:
    like_bebop = Release(4, "Moanin'", "Art Blakey", genres=("Jazz",))

    answer = (
        await requested(tmp_path, {"after": "4", "tag": "Bop"}, like_bebop)
    ).json()

    [suggestion] = answer["suggestions"]
    assert suggestion["duration_ms"] == 25 * 60_000
    assert suggestion["shared"] == ["Jazz"]


async def test_an_untimed_record_has_no_duration(tmp_path: Path) -> None:
    answer = (await requested(tmp_path, {})).json()

    durations: dict[int, Any] = {
        one["discogs_id"]: one["duration_ms"] for one in answer["suggestions"]
    }
    assert durations[3] is None


@pytest.mark.parametrize(
    "params", [{"minutes": "soon"}, {"minutes": "0"}, {"after": "x"}, {"mood": "sad"}]
)
async def test_a_choice_of_no_known_kind_is_refused(
    tmp_path: Path, params: dict[str, str]
) -> None:
    assert (await requested(tmp_path, params)).status_code == 400


async def test_the_answer_says_where_suggestions_are_off(tmp_path: Path) -> None:
    async with client_of(cache_dir=tmp_path) as http:
        answer = (await http.get("/api/suggestions")).json()

    assert answer["suggest"] is False


async def test_the_tags_are_every_records_whatever_is_chosen(tmp_path: Path) -> None:
    more_disco = Release(4, "Risqué", "Chic", genres=("Funk",), styles=("Disco",))

    answer = (await requested(tmp_path, {"tag": "Jazz"}, more_disco)).json()

    assert answer["tags"] == ["Disco", "Bop", "Electronic", "Funk", "Jazz"]


async def requested(
    directory: Path, params: dict[str, str], *more: Release
) -> httpx2.Response:
    releases = fetched(BEBOP, DISCO, UNTIMED, *more)
    JsonReleaseCache(release_cache_path(directory), []).save(releases)
    async with client_of(
        cache_dir=directory,
        history={"enabled": True, "dir": directory / "history"},
        suggest={"enabled": True},
    ) as http:
        return await http.get("/api/suggestions", params=params)


@pytest.mark.parametrize("since_it_ended", [timedelta(minutes=5), timedelta(hours=2)])
async def test_the_record_suggested_after_this_plays_side_is_not_held_back(
    tmp_path: Path, since_it_ended: timedelta
) -> None:
    ended = datetime.now(UTC) - since_it_ended
    began = ended - timedelta(minutes=20)
    history = tmp_path / "history"
    write_listen(history, history_listen(BEBOP.info(), began, ended))
    write_playback(history, history_playback(BEBOP.info(), began, ended))
    write_suggestion(history, DISCO.info(), after_release=BEBOP.info(), at=ended)

    after_it = (await requested(tmp_path, {"after": "1", "tag": "Disco"})).json()
    otherwise = (await requested(tmp_path, {"tag": "Disco"})).json()

    assert after_it["suggestions"][0]["held_back"] is False
    assert otherwise["suggestions"][0]["held_back"] is True


async def test_the_records_an_unknown_duration_leaves_out_are_counted(
    tmp_path: Path,
) -> None:
    timed = (await requested(tmp_path, {"minutes": "25"})).json()
    any_time = (await requested(tmp_path, {})).json()

    assert (timed["unknown"], any_time["unknown"]) == (1, 0)


async def test_a_suggestion_answers_the_longest_side_that_fits(
    tmp_path: Path,
) -> None:
    answer = (await requested(tmp_path, {"tag": "Bop", "side_minutes": "20"})).json()

    assert answer["suggestions"][0]["fitting_side"] == {
        "side": "B",
        "duration_ms": 15 * 60_000,
    }
