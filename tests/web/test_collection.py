from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.places import place_cache_path
from now_spinning.collection.release import (
    RECORDED_AT,
    Company,
    Personnel,
    Release,
    Track,
)
from now_spinning.collection.source import AsPublished
from now_spinning.history.lines import (
    write_fact,
    write_listen,
    write_playback,
    write_suggestion,
)
from now_spinning.playback import Fact
from tests.fakes import history_listen, history_playback
from tests.web.clients import client_of

PLAYED_AT = datetime(2026, 1, 2, 20, tzinfo=UTC)
ENDED_AT = PLAYED_AT + timedelta(minutes=20)
KIND_OF_BLUE = Release(
    discogs_id=1,
    title="Kind of Blue",
    artist="Miles Davis",
    original_year=1959,
    genres=("Jazz",),
    tracks=(
        Track("A1", "So What", 200_000, personnel=(Personnel("Bill Evans", "Piano"),)),
        Track("A2", "Blue in Green", personnel=(Personnel("Bill Evans", "Piano"),)),
    ),
    companies=(
        Company(7, "30th Street Studio", RECORDED_AT),
        Company(8, "A Plant", "Pressed By"),
    ),
)
UNPLAYED = Release(discogs_id=2, title="Big Talk", artist=None)


async def test_the_collection_answers_what_each_record_is_searched_by(
    tmp_path: Path,
) -> None:
    keep(tmp_path, KIND_OF_BLUE)

    answer = (await got(tmp_path, "/api/collection")).json()

    [release] = answer["releases"]
    assert release["artist"] == "Miles Davis"
    assert release["people"] == ["Bill Evans"]
    assert release["studios"] == ["30th Street Studio"]
    assert release["original_year"] == 1959


async def test_the_collection_answers_each_records_plays(tmp_path: Path) -> None:
    keep(tmp_path, KIND_OF_BLUE, UNPLAYED)
    play_kind_of_blue(tmp_path)

    answer = (await got(tmp_path, "/api/collection")).json()

    assert [
        (release["plays"], release["last_played_at"]) for release in answer["releases"]
    ] == [(1, "2026-01-02T20:00:00Z"), (0, None)]


async def test_an_install_yet_to_fetch_answers_an_empty_collection(
    tmp_path: Path,
) -> None:
    answer = (await got(tmp_path, "/api/collection")).json()

    assert answer["releases"] == []
    assert answer["fetched_at"] is None


async def test_the_answer_says_where_the_history_is_off(tmp_path: Path) -> None:
    keep(tmp_path, KIND_OF_BLUE)

    answer = (await got(tmp_path, "/api/collection", history=False)).json()

    assert answer["history"] is False


async def test_a_release_answers_its_tracklist_companies_and_plays(
    tmp_path: Path,
) -> None:
    keep(tmp_path, KIND_OF_BLUE)
    play_kind_of_blue(tmp_path)

    answer = (await got(tmp_path, "/api/collection/1")).json()

    assert [track["title"] for track in answer["tracks"]] == [
        "So What",
        "Blue in Green",
    ]
    assert [company["name"] for company in answer["companies"]] == [
        "30th Street Studio",
        "A Plant",
    ]
    assert answer["played_at"] == ["2026-01-02T20:00:00Z"]


async def test_a_release_not_in_the_collection_is_not_found(tmp_path: Path) -> None:
    keep(tmp_path, KIND_OF_BLUE)

    assert (await got(tmp_path, "/api/collection/9")).status_code == 404


def keep(directory: Path, *releases: Release) -> None:
    JsonReleaseCache(release_cache_path(directory), []).save(AsPublished(releases))


def play_kind_of_blue(directory: Path) -> None:
    info = KIND_OF_BLUE.info()
    write_listen(directory / "history", history_listen(info, PLAYED_AT, ENDED_AT))
    write_playback(directory / "history", history_playback(info, PLAYED_AT, ENDED_AT))


async def got(directory: Path, path: str, *, history: bool = True) -> httpx2.Response:
    settings: dict[str, Any] = {
        "cache_dir": directory,
        "history": {"enabled": history, "dir": directory / "history"},
    }
    async with client_of(**settings) as http:
        return await http.get(path)


@pytest.mark.parametrize("discogs_id", ["x", "-1", "9" * 5000])
async def test_an_id_of_no_release_is_not_found(
    tmp_path: Path, discogs_id: str
) -> None:
    keep(tmp_path, KIND_OF_BLUE)

    assert (await got(tmp_path, f"/api/collection/{discogs_id}")).status_code == 404


async def test_a_record_that_left_the_collection_answers_what_the_history_holds(
    tmp_path: Path,
) -> None:
    keep(tmp_path, UNPLAYED)
    play_kind_of_blue(tmp_path)

    answer = (await got(tmp_path, "/api/collection/1")).json()

    assert answer["in_collection"] is False
    assert answer["summary"]["title"] == "Kind of Blue"
    assert answer["tracks"] == []
    assert answer["played_at"] == ["2026-01-02T20:00:00Z"]


async def test_a_release_answers_what_was_told_of_it_and_when_it_was_suggested(
    tmp_path: Path,
) -> None:
    keep(tmp_path, KIND_OF_BLUE, UNPLAYED)
    play_kind_of_blue(tmp_path)
    history = tmp_path / "history"
    write_fact(
        history, KIND_OF_BLUE.info(), Fact("Played once", "plays", "history"), ENDED_AT
    )
    write_suggestion(
        history, KIND_OF_BLUE.info(), after_release=UNPLAYED.info(), at=PLAYED_AT
    )

    answer = (await got(tmp_path, "/api/collection/1")).json()

    assert [fact["text"] for fact in answer["facts"]] == ["Played once"]
    assert [one["title"] for one in answer["suggested"]] == ["Big Talk"]
    assert [track["listens"] for track in answer["tracks"]] == [1, 0]


async def test_a_release_answers_the_places_known_of_its_making(
    tmp_path: Path,
) -> None:
    keep(tmp_path, KIND_OF_BLUE)
    place_cache_path(tmp_path).write_text(
        '{"7": {"latitude": 40.7, "longitude": -74.0}}', encoding="utf-8"
    )

    answer = (await got(tmp_path, "/api/collection/1")).json()

    assert [origin["company"] for origin in answer["origins"]] == ["30th Street Studio"]


async def test_a_record_the_history_only_suggested_is_answered(tmp_path: Path) -> None:
    write_suggestion(
        tmp_path / "history",
        KIND_OF_BLUE.info(),
        after_release=UNPLAYED.info(),
        at=PLAYED_AT,
    )

    answer = (await got(tmp_path, "/api/collection/1")).json()

    assert answer["summary"]["title"] == "Kind of Blue"
    assert [one["title"] for one in answer["suggested"]] == ["Big Talk"]
