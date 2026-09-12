"""What a finished record is answered with, and what it leaves behind."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import RecommendConfig
from now_spinning.notify.recommend import HistoryRecommender
from now_spinning.playback import ReleaseInfo, Suggested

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


def a_recommender(tmp_path: Path, *releases: Release) -> HistoryRecommender:
    return HistoryRecommender(
        RecommendConfig(enabled=True),
        InMemoryCollection(list(releases)),
        history_dir=tmp_path,
    )


def suggestions(tmp_path: Path) -> list[dict[str, Any]]:
    return [
        line
        for path in sorted(tmp_path.glob("*.jsonl"))
        for line in map(json.loads, path.read_text(encoding="utf-8").splitlines())
        if line["kind"] == "suggestion"
    ]


async def test_a_finished_record_is_answered_with_one_like_it(tmp_path: Path) -> None:
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ, ROCK)

    suggested = await recommender.suggest(JAZZ.discogs_id, AT)

    assert suggested == Suggested(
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

    suggested = await recommender.suggest(JAZZ.discogs_id, AT)

    assert suggested is not None
    assert suggested.release.discogs_id == MORE_JAZZ.discogs_id


async def test_a_shelf_of_one_record_has_nothing_to_say(tmp_path: Path) -> None:
    recommender = a_recommender(tmp_path, JAZZ)

    assert await recommender.suggest(JAZZ.discogs_id, AT) is None
    assert suggestions(tmp_path) == []


async def test_a_record_the_shelf_no_longer_holds_is_answered_by_the_history_alone(
    tmp_path: Path,
) -> None:
    """The record is off the shelf, so there is nothing to be like, and the
    shelf is still ranked by what has waited longest."""
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ)

    suggested = await recommender.suggest(ROCK.discogs_id, AT)

    assert suggested is not None
    assert suggested.shared == ()
    assert suggestions(tmp_path)[0]["after"] is None


async def test_what_was_suggested_is_written_down_beside_what_was_played(
    tmp_path: Path,
) -> None:
    """A suggestion nobody took is the only trace that it was made."""
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ)

    await recommender.suggest(JAZZ.discogs_id, AT)

    (suggestion,) = suggestions(tmp_path)
    assert suggestion["started_at"] == "2026-08-08T21:30:00Z"
    assert suggestion["release"]["artist"] == "Chet Baker"
    assert suggestion["after"]["title"] == "Kind Of Blue"


async def test_a_record_suggested_and_declined_is_not_suggested_again(
    tmp_path: Path,
) -> None:
    """Nothing about a declined record moves, so without the suggestion it
    left behind the shelf would answer the same way every night."""
    recommender = a_recommender(tmp_path, JAZZ, MORE_JAZZ, ROCK)

    first = await recommender.suggest(JAZZ.discogs_id, AT)
    second = await recommender.suggest(JAZZ.discogs_id, AT)

    assert first is not None and second is not None
    assert first.release.discogs_id == MORE_JAZZ.discogs_id
    assert second.release.discogs_id == ROCK.discogs_id
