from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.history.lines import write_listen, write_playback
from now_spinning.history.listens import Listen, Playback
from now_spinning.history.naming import NamedSide, sides_to_name
from now_spinning.playback import IdentifiedAs

OWNED = Release(
    discogs_id=1,
    artist="Anarbor",
    title="Free Your Mind",
    tracks=(
        Track("A1", "Let The Games Begin"),
        Track("A2", "Halfway Sober"),
        Track("B1", "You And I"),
    ),
)
ANOTHER_PRESSING = Release(
    discogs_id=2, artist="Anarbor", title="Free Your Mind", tracks=OWNED.tracks
)
SIDE_A = ("Let The Games Begin", "Halfway Sober")
NOW = datetime(2026, 12, 14, 22, 0, tzinfo=UTC)
TRACK_S = 200


def test_every_listen_of_a_side_is_named_by_its_track(tmp_path: Path) -> None:
    write_side(tmp_path, SIDE_A)

    [named_side] = named(tmp_path, OWNED)

    assert positions(named_side) == ["A1", "A2"]
    assert named_side.playback.identity.release == OWNED.info()


def test_a_listen_nothing_identified_leaves_the_others_to_be_named(
    tmp_path: Path,
) -> None:
    write_side(tmp_path, (None, "Halfway Sober"))

    [named_side] = named(tmp_path, OWNED)

    assert positions(named_side) == ["A2"]
    assert named_side.playback.listens == 2


@pytest.mark.parametrize(
    "titles",
    [
        pytest.param(("Let The Games Begin", "Another Song"), id="a-track-not-on-it"),
        pytest.param(("Let The Games Begin", "You And I"), id="tracks-of-two-sides"),
        pytest.param((None, None), id="nothing-identified"),
    ],
)
def test_a_side_the_release_does_not_explain_stays_unnamed(
    tmp_path: Path, titles: tuple[str | None, ...]
) -> None:
    write_side(tmp_path, titles)

    assert named(tmp_path, OWNED) == []


def test_a_side_two_releases_explain_stays_unnamed(tmp_path: Path) -> None:
    write_side(tmp_path, SIDE_A)

    assert named(tmp_path, OWNED, ANOTHER_PRESSING) == []


def test_a_side_by_another_artist_stays_unnamed(tmp_path: Path) -> None:
    write_side(tmp_path, SIDE_A, artist="Justin Hurwitz")

    assert named(tmp_path, OWNED) == []


def test_another_artists_closer_title_does_not_hide_the_release(tmp_path: Path) -> None:
    write_side(tmp_path, ("You And Me",))
    same_title = Release(
        discogs_id=3,
        artist="Alice Ivy",
        title="Other",
        tracks=(Track("A1", "You And Me"),),
    )

    [named_side] = named(tmp_path, OWNED, same_title)

    assert positions(named_side) == ["B1"]


def test_a_listen_of_the_side_still_playing_is_left_to_it(tmp_path: Path) -> None:
    write_side(tmp_path, SIDE_A[:1], started_at=NOW - timedelta(seconds=2 * TRACK_S))
    write_listen(
        tmp_path,
        Listen(
            started_at=NOW - timedelta(seconds=TRACK_S),
            ended_at=NOW,
            identity=None,
            corrected=False,
            ended_side=False,
            identified_as=IdentifiedAs("Anarbor", "Halfway Sober", None),
        ),
    )

    [named_side] = named(tmp_path, OWNED)

    assert positions(named_side) == ["A1"]


@pytest.mark.parametrize(("days_ago", "is_named"), [(29, True), (31, False)])
def test_a_side_is_named_only_within_thirty_days(
    tmp_path: Path, days_ago: int, is_named: bool
) -> None:
    write_side(tmp_path, SIDE_A, started_at=NOW - timedelta(days=days_ago))

    assert bool(named(tmp_path, OWNED)) is is_named


@pytest.mark.parametrize(
    ("titles", "last_played_s", "ended_side"),
    [
        pytest.param(SIDE_A, TRACK_S, True, id="last-track-played"),
        pytest.param(SIDE_A, TRACK_S // 2, False, id="last-track-cut-short"),
        pytest.param(SIDE_A[:1], TRACK_S, False, id="lifted-before-the-last-track"),
    ],
)
def test_a_named_side_ended_where_its_last_track_played_out(
    tmp_path: Path, titles: tuple[str, ...], last_played_s: int, ended_side: bool
) -> None:
    write_side(tmp_path, titles, last_played_s=last_played_s)

    [named_side] = named(tmp_path, OWNED)

    assert named_side.playback.ended_side is ended_side
    assert named_side.listens[-1].ended_side is ended_side


def write_side(
    directory: Path,
    titles: tuple[str | None, ...],
    *,
    artist: str = "Anarbor",
    started_at: datetime = NOW - timedelta(hours=1),
    last_played_s: int = TRACK_S,
) -> None:
    """Tracks of TRACK_S back to back, each identified by its title, or by
    nothing where that is None."""
    played_s = [TRACK_S] * (len(titles) - 1) + [last_played_s]
    starts = [started_at + timedelta(seconds=TRACK_S * n) for n in range(len(titles))]
    for title, at, seconds in zip(titles, starts, played_s, strict=True):
        write_listen(
            directory,
            Listen(
                started_at=at,
                ended_at=at + timedelta(seconds=seconds),
                identity=None,
                corrected=False,
                ended_side=False,
                identified_as=(
                    None
                    if title is None
                    else IdentifiedAs(artist, title, TRACK_S * 1000)
                ),
            ),
        )
    write_playback(
        directory,
        Playback(
            started_at=started_at,
            ended_at=starts[-1] + timedelta(seconds=last_played_s),
            identity=None,
            listens=len(titles),
            ended_side=False,
        ),
    )


def named(directory: Path, *releases: Release) -> list[NamedSide]:
    return sides_to_name(
        directory, InMemoryCollection(releases), min_title_similarity=0.8, now=NOW
    )


def positions(named_side: NamedSide) -> list[str]:
    return [listen.identity.track.position for listen in named_side.listens]
