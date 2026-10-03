import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from now_spinning.history import read

AT = datetime(2026, 8, 8, 20, 14, 0, tzinfo=UTC)


def test_an_unwritten_history_is_empty_rather_than_missing(tmp_path: Path) -> None:
    history = read(tmp_path / "history")

    assert history.began_at is None
    assert history.plays == {}


def test_a_record_is_last_played_when_it_last_went_on(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z"),
        playback_line(at="2026-07-09T21:00:00Z"),
    )

    history = read(tmp_path)

    assert history.last_played(12345) == datetime(2026, 7, 9, 21, tzinfo=UTC)
    assert history.plays[12345].plays == 2


def test_a_record_the_history_never_saw_was_played_at_no_moment(
    tmp_path: Path,
) -> None:
    written(tmp_path, "2026-07", playback_line(at="2026-07-02T20:00:00Z"))

    history = read(tmp_path)

    assert history.last_played(999) is None


def test_months_are_read_together(tmp_path: Path) -> None:
    written(tmp_path, "2026-07", playback_line(at="2026-07-31T20:00:00Z"))
    written(
        tmp_path, "2026-08", playback_line(at="2026-08-01T20:00:00Z", release_id=999)
    )

    history = read(tmp_path)

    assert set(history.plays) == {12345, 999}


def test_the_history_begins_at_the_earliest_thing_it_holds(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-04T09:00:00Z", release_id=None),
        listen_line(at="2026-07-04T09:02:00Z"),
    )

    history = read(tmp_path)

    assert history.began_at == datetime(2026, 7, 4, 9, tzinfo=UTC)


def test_a_side_nothing_identified_dates_the_history_and_nothing_else(
    tmp_path: Path,
) -> None:
    written(
        tmp_path, "2026-07", playback_line(at="2026-07-04T09:00:00Z", release_id=None)
    )

    history = read(tmp_path)

    assert history.began_at == datetime(2026, 7, 4, 9, tzinfo=UTC)
    assert history.plays == {}


def test_a_torn_last_line_costs_the_line_and_not_the_archive(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z"),
        '{"v": 1, "kind": "playback", "started_a',
    )

    history = read(tmp_path)

    assert history.plays[12345].plays == 1


def test_a_record_is_counted_once_a_side_rather_than_once_a_track(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", side="A"),
        listen_line(at="2026-07-02T20:01:00Z"),
        listen_line(at="2026-07-02T20:06:00Z"),
        listen_line(at="2026-07-02T20:12:00Z"),
    )

    history = read(tmp_path)

    assert history.plays[12345].plays == 1
    assert history.plays[12345].on_side("A") == (datetime(2026, 7, 2, 20, tzinfo=UTC),)


def listen_line(*, at: str, release_id: int | None = 12345) -> dict[str, Any]:
    release = None if release_id is None else {"discogs_id": release_id}
    return {"v": 1, "kind": "listen", "started_at": at, "release": release}


def test_the_sides_of_one_play_are_counted_once(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        playback_line(
            at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"
        ),
        playback_line(
            at="2026-09-05T20:06:29Z", until="2026-09-05T20:20:57Z", side="B"
        ),
        playback_line(
            at="2026-09-05T20:24:08Z", until="2026-09-05T20:37:27Z", side="C"
        ),
        playback_line(
            at="2026-09-05T20:38:38Z", until="2026-09-05T20:50:56Z", side="D"
        ),
    )

    release_plays = read(tmp_path).plays[12345]

    assert release_plays.plays == 1
    assert release_plays.at == (datetime(2026, 9, 5, 19, 52, 1, tzinfo=UTC),)
    assert len(release_plays.on_side("A")) == 1
    assert release_plays.last_ended_at == datetime(2026, 9, 5, 20, 50, 56, tzinfo=UTC)


def test_a_side_put_on_again_hours_later_is_another_play(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        playback_line(
            at="2026-09-05T10:00:00Z", until="2026-09-05T10:20:00Z", side="A"
        ),
        playback_line(
            at="2026-09-05T21:00:00Z", until="2026-09-05T21:20:00Z", side="A"
        ),
    )

    assert read(tmp_path).plays[12345].plays == 2


def test_before_leaves_out_the_play_still_going(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        playback_line(
            at="2026-08-10T20:00:00Z", until="2026-08-10T20:20:00Z", side="A"
        ),
        playback_line(
            at="2026-08-10T20:21:00Z", until="2026-08-10T20:40:00Z", side="B"
        ),
        playback_line(
            at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"
        ),
    )
    release_plays = read(tmp_path).plays[12345]

    earlier_release_plays = release_plays.before(
        datetime(2026, 9, 5, 20, 20, 57, tzinfo=UTC)
    )

    assert earlier_release_plays is not None
    assert earlier_release_plays.at == (datetime(2026, 8, 10, 20, tzinfo=UTC),)
    assert earlier_release_plays.on_side("A") == (
        datetime(2026, 8, 10, 20, tzinfo=UTC),
    )
    assert earlier_release_plays.on_side("B") == (
        datetime(2026, 8, 10, 20, 21, tzinfo=UTC),
    )


def test_before_keeps_a_play_that_had_ended(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        playback_line(
            at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"
        ),
    )
    release_plays = read(tmp_path).plays[12345]

    assert release_plays.before(datetime(2026, 9, 6, 20, tzinfo=UTC)) == release_plays


def test_a_record_the_archive_saw_only_tonight_has_nothing_before(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-09",
        playback_line(
            at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"
        ),
    )
    release_plays = read(tmp_path).plays[12345]

    assert release_plays.before(datetime(2026, 9, 5, 20, 20, 57, tzinfo=UTC)) is None


def written(directory: Path, month: str, *lines: dict[str, Any] | str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{month}.jsonl"
    path.write_text(
        "".join(
            f"{line if isinstance(line, str) else json.dumps(line)}\n" for line in lines
        ),
        encoding="utf-8",
    )
    return path


def playback_line(
    *,
    at: str,
    release_id: int | None = 12345,
    side: str | None = None,
    until: str | None = None,
) -> dict[str, Any]:
    release = None if release_id is None else {"discogs_id": release_id}
    return {
        "v": 1,
        "kind": "playback",
        "started_at": at,
        "ended_at": until,
        "release": release,
        "side": side,
    }
