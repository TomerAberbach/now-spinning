from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.release import Release
from now_spinning.history.lines import (
    write_fact,
    write_listen,
    write_playback,
    write_suggestion,
)
from now_spinning.playback import Fact, ReleaseInfo
from tests.collection.fakes import fetched
from tests.fakes import history_listen, history_playback
from tests.web.clients import client_of

NOON = datetime(2026, 1, 2, 12, tzinfo=UTC)
MOANIN = ReleaseInfo(2, "Art Blakey", "Moanin'", None)
KIND_OF_BLUE = ReleaseInfo(1, "Miles Davis", "Kind of Blue", "https://cover")


async def test_the_timeline_names_each_side_and_its_tracks(tmp_path: Path) -> None:
    own(tmp_path)
    play_on(tmp_path, NOON)

    answer = await timeline_of(tmp_path)

    [side] = answer["days"][0]["sides"]
    assert (side["release"]["title"], side["side"]) == ("Kind of Blue", "A")
    assert side["release"]["cover_image"] == "https://cover"
    assert [listen["title"] for listen in side["listens"]] == ["Opener"]


async def test_a_track_after_midnight_is_heard_on_the_day_it_began(
    tmp_path: Path,
) -> None:
    before_midnight = datetime(2026, 1, 2, 23, 50).astimezone()
    after_midnight = before_midnight + timedelta(minutes=15)
    ended_at = after_midnight + timedelta(minutes=5)
    history = tmp_path / "history"
    write_listen(history, history_listen(KIND_OF_BLUE, before_midnight, after_midnight))
    write_listen(history, history_listen(KIND_OF_BLUE, after_midnight, ended_at))
    write_playback(history, history_playback(KIND_OF_BLUE, before_midnight, ended_at))

    answer = await timeline_of(tmp_path)

    [day] = answer["days"]
    [side] = day["sides"]
    assert day["day"] == "2026-01-02"
    assert [listen["day"] for listen in side["listens"]] == ["2026-01-02", "2026-01-03"]


async def test_a_record_that_left_the_collection_keeps_its_name(
    tmp_path: Path,
) -> None:
    play_on(tmp_path, NOON)

    answer = await timeline_of(tmp_path)

    [side] = answer["days"][0]["sides"]
    assert side["release"]["title"] == "Kind of Blue"


async def test_the_days_before_a_page_are_asked_for_with_its_before(
    tmp_path: Path,
) -> None:
    for day in range(16):
        play_on(tmp_path, NOON + timedelta(days=day))

    newest = await timeline_of(tmp_path)
    rest = await timeline_of(tmp_path, before=newest["before"])

    assert [len(newest["days"]), len(rest["days"])] == [14, 2]
    assert rest["before"] is None


async def test_every_page_answers_every_day_played_on(tmp_path: Path) -> None:
    for day in range(16):
        play_on(tmp_path, NOON + timedelta(days=day))

    answer = await timeline_of(tmp_path, before="2026-01-04")

    assert len(answer["played_days"]) == 16


async def test_a_side_answers_the_fact_and_the_suggestion_at_its_end(
    tmp_path: Path,
) -> None:
    play_on(tmp_path, NOON)
    ended_at = NOON + timedelta(minutes=20)
    history = tmp_path / "history"
    write_fact(
        history, KIND_OF_BLUE, Fact("Played twice", "plays", "history"), ended_at
    )
    write_suggestion(history, MOANIN, after_release=KIND_OF_BLUE, at=ended_at)

    answer = await timeline_of(tmp_path)

    [side] = answer["days"][0]["sides"]
    assert side["fact"] == "Played twice"
    assert side["suggested"]["release"]["title"] == "Moanin'"


async def test_a_before_that_is_no_date_is_refused(tmp_path: Path) -> None:
    response = await requested(tmp_path, before="yesterday")

    assert response.status_code == 400


async def test_the_timeline_says_where_the_history_is_off(tmp_path: Path) -> None:
    async with client_of(cache_dir=tmp_path) as http:
        answer = (await http.get("/api/history")).json()

    assert answer["history"] is False


def own(directory: Path) -> None:
    release = Release(
        1, "Kind of Blue", "Miles Davis", cover_image=KIND_OF_BLUE.cover_image
    )
    JsonReleaseCache(release_cache_path(directory), []).save(fetched(release))


def play_on(directory: Path, at: datetime) -> None:
    ended_at = at + timedelta(minutes=20)
    history = directory / "history"
    write_listen(history, history_listen(KIND_OF_BLUE, at, ended_at))
    write_playback(history, history_playback(KIND_OF_BLUE, at, ended_at))


async def timeline_of(directory: Path, **params: str) -> Any:
    return (await requested(directory, **params)).json()


async def requested(directory: Path, **params: str) -> httpx2.Response:
    async with client_of(
        cache_dir=directory,
        history={"enabled": True, "dir": directory / "history"},
    ) as http:
        return await http.get("/api/history", params=params)
