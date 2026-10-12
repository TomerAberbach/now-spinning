from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import RecommendConfig
from now_spinning.history import read
from now_spinning.history.lines import write_listen, write_playback, write_suggestion
from now_spinning.notify.recommender import HistoryRecommender
from tests import fakes


async def test_a_finished_record_is_answered_with_one_like_it(tmp_path: Path) -> None:
    recommender = a_recommender(JAZZ, MORE_JAZZ, ROCK)

    suggestion = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path), side_started_at=AT
    )

    assert suggestion is not None
    assert suggestion.release == MORE_JAZZ
    assert suggestion.shared == ("Jazz", "Modal")


async def test_the_record_that_just_played_is_not_the_answer(tmp_path: Path) -> None:
    recommender = a_recommender(JAZZ, MORE_JAZZ)

    suggestion = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path), side_started_at=AT
    )

    assert suggestion is not None
    assert suggestion.release.discogs_id == MORE_JAZZ.discogs_id


async def test_a_collection_of_one_record_has_nothing_to_say(tmp_path: Path) -> None:
    recommender = a_recommender(JAZZ)

    assert (
        await recommender.suggest(
            JAZZ.discogs_id, AT, history=read(tmp_path), side_started_at=AT
        )
        is None
    )


async def test_a_record_the_collection_no_longer_holds_is_answered_by_the_history_alone(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(JAZZ, MORE_JAZZ)

    suggestion = await recommender.suggest(
        ROCK.discogs_id, AT, history=read(tmp_path), side_started_at=AT
    )

    assert suggestion is not None
    assert suggestion.shared == ()


async def test_one_suggestion_reads_the_collection_once(tmp_path: Path) -> None:
    collection = CountingCollection([JAZZ, MORE_JAZZ])
    recommender = HistoryRecommender(RecommendConfig(enabled=True), collection)

    await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path), side_started_at=AT
    )

    assert collection.reads == 1


class CountingCollection(InMemoryCollection):
    def __init__(self, releases: Sequence[Release]) -> None:
        super().__init__(releases)
        self.reads = 0

    @property
    def releases(self) -> Sequence[Release]:
        self.reads += 1
        return super().releases


async def test_a_record_suggested_and_declined_is_not_suggested_again(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(JAZZ, MORE_JAZZ, ROCK)

    next_evening = AT + timedelta(days=1)
    first_suggestion = await recommender.suggest(
        JAZZ.discogs_id,
        AT,
        history=read(tmp_path),
        side_started_at=AT - timedelta(minutes=20),
    )
    assert first_suggestion is not None
    write_suggestion(
        tmp_path, first_suggestion.release.info(), after_release=JAZZ.info(), at=AT
    )

    second_suggestion = await recommender.suggest(
        JAZZ.discogs_id,
        next_evening,
        history=read(tmp_path),
        side_started_at=next_evening - timedelta(minutes=20),
    )

    assert second_suggestion is not None
    assert first_suggestion.release.discogs_id == MORE_JAZZ.discogs_id
    assert second_suggestion.release.discogs_id == ROCK.discogs_id


async def test_the_sides_of_one_play_are_suggested_the_same_record(
    tmp_path: Path,
) -> None:
    recommender = a_recommender(JAZZ, MORE_JAZZ, ROCK)
    side_a_started_at = AT - timedelta(minutes=45)
    side_b_started_at = AT - timedelta(minutes=20)
    first_suggestion = await recommender.suggest(
        JAZZ.discogs_id,
        side_b_started_at - timedelta(minutes=2),
        history=read(tmp_path),
        side_started_at=side_a_started_at,
    )
    assert first_suggestion is not None
    played_side(
        tmp_path, JAZZ, side_a_started_at, side_b_started_at - timedelta(minutes=2)
    )
    write_suggestion(
        tmp_path,
        first_suggestion.release.info(),
        after_release=JAZZ.info(),
        at=side_b_started_at - timedelta(minutes=2),
    )

    second_suggestion = await recommender.suggest(
        JAZZ.discogs_id, AT, history=read(tmp_path), side_started_at=side_b_started_at
    )

    assert second_suggestion is not None
    assert second_suggestion.release == first_suggestion.release


def played_side(
    directory: Path, release: Release, started_at: datetime, ended_at: datetime
) -> None:
    write_listen(directory, fakes.history_listen(release.info(), started_at, ended_at))
    write_playback(
        directory, fakes.history_playback(release.info(), started_at, ended_at)
    )


def a_recommender(*releases: Release) -> HistoryRecommender:
    return HistoryRecommender(
        RecommendConfig(enabled=True), InMemoryCollection(list(releases))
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
