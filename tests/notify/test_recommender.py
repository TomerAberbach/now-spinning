import json
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import RecommendConfig
from now_spinning.history import read
from now_spinning.journal.reader import of_kind
from now_spinning.notify.recommender import HistoryRecommender
from now_spinning.playback import ReleaseInfo, SuggestedRelease


async def test_a_finished_record_is_answered_with_one_like_it(tmp_path: Path) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ, ROCK)

    suggested_release = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path)
    )

    assert suggested_release == SuggestedRelease(
        release=ReleaseInfo(
            discogs_id=MORE_JAZZ.discogs_id,
            artist="Chet Baker",
            title="Chet Baker Sings",
            cover_image=None,
        ),
        shared=("Jazz", "Modal"),
    )


async def test_the_record_that_just_played_is_not_the_answer(tmp_path: Path) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ)

    suggested_release = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path)
    )

    assert suggested_release is not None
    assert suggested_release.release.discogs_id == MORE_JAZZ.discogs_id


async def test_a_collection_of_one_record_has_nothing_to_say(tmp_path: Path) -> None:
    recommender = a_recommender(tmp_path, JAZZ)

    assert (
        await recommender.suggest(JAZZ.discogs_id, AT, history=read(tmp_path)) is None
    )
    assert suggestions(tmp_path) == []


async def test_a_record_the_collection_no_longer_holds_is_answered_by_the_history_alone(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ)

    suggested_release = await recommender.suggest(
        ROCK.discogs_id, AT, history=read(tmp_path)
    )

    assert suggested_release is not None
    assert suggested_release.shared == ()
    assert suggestions(tmp_path)[0]["after"] is None


async def test_what_was_suggested_is_written_down_beside_what_was_played(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ)

    await recommender.suggest(JAZZ.discogs_id, AT, history=read(tmp_path))

    (suggestion,) = suggestions(tmp_path)
    assert suggestion["started_at"] == "2026-08-08T21:30:00Z"
    assert suggestion["release"]["artist"] == "Chet Baker"
    assert suggestion["after"]["title"] == "Kind Of Blue"


def suggestions(tmp_path: Path) -> list[dict[str, Any]]:
    return [
        line
        for path in sorted(tmp_path.glob("*.jsonl"))
        for line in map(json.loads, path.read_text(encoding="utf-8").splitlines())
        if line["kind"] == "suggestion"
    ]


async def test_a_record_suggested_and_declined_is_not_suggested_again(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ, ROCK)

    first_suggested_release = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path)
    )
    second_suggested_release = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path)
    )

    assert first_suggested_release is not None and second_suggested_release is not None
    assert first_suggested_release.release.discogs_id == MORE_JAZZ.discogs_id
    assert second_suggested_release.release.discogs_id == ROCK.discogs_id


async def test_the_journal_names_the_day_last_played_on_the_listeners_clock(
    tmp_path: Path, journal_file: Path, los_angeles: None
) -> None:
    came_home_late = replace(MORE_JAZZ, date_added="2026-08-08T03:00:00Z")
    recommender = a_recommender(tmp_path, JAZZ, came_home_late)

    await recommender.suggest(JAZZ.discogs_id, AT, history=read(tmp_path))

    (suggested,) = of_kind(journal_file, "recommend.suggested")
    assert suggested["last_played"] == "2026-08-07"


@pytest.fixture
def los_angeles(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def a_recommender(tmp_path: Path, *releases: Release) -> HistoryRecommender:
    return HistoryRecommender(
        RecommendConfig(enabled=True),
        InMemoryCollection(list(releases)),
        history_dir=tmp_path,
    )


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)

JAZZ = Release(
    discogs_id=1,
    title="Kind Of Blue",
    artist="Miles Davis",
    tracks=(Track("A1", "So What", 200_000),),
    genres=("Jazz",),
    styles=("Modal",),
)
MORE_JAZZ = Release(
    discogs_id=2,
    title="Chet Baker Sings",
    artist="Chet Baker",
    tracks=(Track("A1", "Let's Get Lost", 200_000),),
    genres=("Jazz",),
    styles=("Modal",),
)
ROCK = Release(
    discogs_id=3,
    title="Light Me Up",
    artist="The Pretty Reckless",
    tracks=(Track("A1", "My Medicine", 200_000),),
    genres=("Rock",),
)
