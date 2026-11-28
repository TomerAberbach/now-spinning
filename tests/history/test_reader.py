import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from now_spinning.history import HistoryReader, read

AT = datetime(2026, 8, 8, 20, 14, 0, tzinfo=UTC)


def test_an_unwritten_history_is_empty_rather_than_missing(tmp_path: Path) -> None:
    history = read(tmp_path / "history")

    assert history.began_at is None
    assert history.plays == {}


def test_a_record_is_last_played_when_it_last_went_on(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        *heard_side(at="2026-07-02T20:00:00Z"),
        *heard_side(at="2026-07-09T21:00:00Z"),
    )

    history = read(tmp_path)

    assert history.last_played(12345) == datetime(2026, 7, 9, 21, tzinfo=UTC)
    assert history.plays[12345].plays == 2


def test_a_record_the_history_never_saw_was_played_at_no_moment(
    tmp_path: Path,
) -> None:
    written(tmp_path, "2026-07", *heard_side(at="2026-07-02T20:00:00Z"))

    history = read(tmp_path)

    assert history.last_played(999) is None


def test_months_are_read_together(tmp_path: Path) -> None:
    written(tmp_path, "2026-07", *heard_side(at="2026-07-31T20:00:00Z"))
    written(tmp_path, "2026-08", *heard_side(at="2026-08-01T20:00:00Z", release_id=999))

    history = read(tmp_path)

    assert set(history.plays) == {12345, 999}


def test_the_history_begins_at_the_earliest_thing_it_holds(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-04T09:00:00Z", release_id=None),
        listen_line(at="2026-07-04T09:02:00Z", until="2026-07-04T09:06:00Z"),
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


def test_a_torn_last_line_costs_the_line_and_not_the_history(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        *heard_side(at="2026-07-02T20:00:00Z"),
        '{"v": 1, "kind": "playback", "started_a',
    )

    history = read(tmp_path)

    assert history.plays[12345].plays == 1


def test_a_moment_with_no_offset_is_read_as_utc(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        *heard_side(at="2026-07-02T20:00:00Z"),
        *heard_side(at="2026-07-09T21:00:00"),
    )

    history = read(tmp_path)

    assert history.last_played(12345) == datetime(2026, 7, 9, 21, tzinfo=UTC)


def test_a_boolean_names_no_release(tmp_path: Path) -> None:
    written(
        tmp_path, "2026-07", *heard_side(at="2026-07-02T20:00:00Z", release_id=True)
    )

    assert read(tmp_path).plays == {}


def test_a_month_written_since_the_last_read_is_read_again(tmp_path: Path) -> None:
    first = heard_side(at="2026-07-02T20:00:00Z")
    written(tmp_path, "2026-07", *first)
    history_reader = HistoryReader(tmp_path)
    history_reader.read()
    written(tmp_path, "2026-07", *first, *heard_side(at="2026-07-09T21:00:00Z"))

    assert history_reader.read().plays[12345].plays == 2


def test_a_record_is_counted_once_a_side_rather_than_once_a_track(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:18:00Z", side="A"
        ),
        listen_line(at="2026-07-02T20:01:00Z", until="2026-07-02T20:06:00Z"),
        listen_line(at="2026-07-02T20:06:00Z", until="2026-07-02T20:12:00Z"),
        listen_line(at="2026-07-02T20:12:00Z", until="2026-07-02T20:18:00Z"),
    )

    history = read(tmp_path)

    assert history.plays[12345].plays == 1
    assert history.plays[12345].on_side("A") == (datetime(2026, 7, 2, 20, tzinfo=UTC),)


def test_a_side_lifted_before_half_a_track_played_is_no_play(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:01:00Z"),
        listen_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:01:00Z"),
    )

    history = read(tmp_path)

    assert history.plays == {}
    assert history.began_at == datetime(2026, 7, 2, 20, tzinfo=UTC)


def test_a_side_is_played_once_one_of_its_tracks_was_heard(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:06:00Z"),
        listen_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:01:00Z"),
        listen_line(at="2026-07-02T20:01:00Z", until="2026-07-02T20:03:00Z"),
        listen_line(at="2026-07-02T20:03:00Z", until="2026-07-02T20:06:00Z"),
    )

    assert read(tmp_path).plays[12345].plays == 1


def test_a_track_dropped_into_partway_counts_from_the_needle_drop(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:03:00Z", until="2026-07-02T20:04:00Z"),
        listen_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:04:00Z"),
    )

    assert read(tmp_path).plays == {}


def test_a_long_track_is_heard_before_half_of_it_played(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:04:00Z"),
        listen_line(
            at="2026-07-02T20:00:00Z",
            until="2026-07-02T20:04:00Z",
            duration_ms=17 * 60_000,
        ),
    )

    assert read(tmp_path).plays[12345].plays == 1


def test_a_track_with_no_duration_is_heard_after_the_cap(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:04:00Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:04:00Z", duration_ms=None
        ),
        playback_line(at="2026-07-02T22:00:00Z", until="2026-07-02T22:03:00Z"),
        listen_line(
            at="2026-07-02T22:00:00Z", until="2026-07-02T22:03:00Z", duration_ms=None
        ),
    )

    assert read(tmp_path).plays[12345].at == (datetime(2026, 7, 2, 20, tzinfo=UTC),)


def test_a_side_settled_late_is_played_by_a_track_heard_in_doubt(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:05:00Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:04:00Z", release_id=None
        ),
        listen_line(at="2026-07-02T20:04:00Z", until="2026-07-02T20:05:00Z"),
    )

    assert read(tmp_path).plays[12345].plays == 1


def test_a_track_with_no_duration_played_through_is_heard(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:02:40Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:02:30Z", duration_ms=None
        ),
        listen_line(
            at="2026-07-02T20:02:30Z", until="2026-07-02T20:02:40Z", duration_ms=None
        ),
        playback_line(at="2026-07-02T22:00:00Z", until="2026-07-02T22:02:30Z"),
        listen_line(
            at="2026-07-02T22:00:00Z",
            until="2026-07-02T22:02:30Z",
            duration_ms=None,
            ended_side=True,
        ),
    )

    assert read(tmp_path).plays[12345].plays == 2


def test_a_side_put_back_on_is_heard_by_a_track_dated_from_before_the_lift(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:05:00Z"),
        playback_line(at="2026-07-02T20:06:00Z", until="2026-07-02T20:10:00Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:10:00Z", ended_side=True
        ),
    )

    [play] = read(tmp_path).plays[12345].at

    assert play == datetime(2026, 7, 2, 20, 6, tzinfo=UTC)


def test_a_track_heard_on_the_side_counts_past_an_overlapping_one(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:20:00Z"),
        listen_line(at="2026-07-02T19:50:00Z", until="2026-07-02T20:10:00Z"),
        listen_line(
            at="2026-07-02T19:55:00Z", until="2026-07-02T19:58:00Z", release_id=999
        ),
    )

    assert read(tmp_path).plays[12345].plays == 1


def test_a_track_of_another_record_is_not_heard_on_the_side(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:20:00Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:10:00Z", release_id=999
        ),
    )

    assert read(tmp_path).plays == {}


def test_a_track_shorter_than_half_a_minute_is_never_heard(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        playback_line(at="2026-07-02T20:00:00Z", until="2026-07-02T20:00:30Z"),
        listen_line(
            at="2026-07-02T20:00:00Z", until="2026-07-02T20:00:20Z", duration_ms=20_000
        ),
        listen_line(
            at="2026-07-02T20:00:20Z", until="2026-07-02T20:00:30Z", duration_ms=200_000
        ),
    )

    assert read(tmp_path).plays == {}


def heard_side(
    *,
    at: str,
    release_id: int | bool | None = 12345,
    side: str | None = None,
    until: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    ended = until or (datetime.fromisoformat(at) + timedelta(minutes=20)).isoformat()
    return (
        playback_line(at=at, release_id=release_id, side=side, until=ended),
        listen_line(at=at, until=ended, release_id=release_id),
    )


def listen_line(
    *,
    at: str,
    until: str,
    release_id: int | bool | None = 12345,
    duration_ms: int | None = 240_000,
    ended_side: bool = False,
) -> dict[str, Any]:
    release = None if release_id is None else {"discogs_id": release_id}
    return {
        "v": 1,
        "kind": "listen",
        "started_at": at,
        "ended_at": until,
        "release": release,
        "track": {"duration_ms": duration_ms},
        "ended_side": ended_side,
    }


def test_the_sides_of_one_play_are_counted_once(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        *heard_side(at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"),
        *heard_side(at="2026-09-05T20:06:29Z", until="2026-09-05T20:20:57Z", side="B"),
        *heard_side(at="2026-09-05T20:24:08Z", until="2026-09-05T20:37:27Z", side="C"),
        *heard_side(at="2026-09-05T20:38:38Z", until="2026-09-05T20:50:56Z", side="D"),
    )

    release_plays = read(tmp_path).plays[12345]

    assert release_plays.plays == 1
    assert release_plays.at == (datetime(2026, 9, 5, 19, 52, 1, tzinfo=UTC),)
    assert len(release_plays.on_side("A")) == 1
    assert release_plays.last_ended_at == datetime(2026, 9, 5, 20, 50, 56, tzinfo=UTC)


def test_a_side_with_no_name_is_counted_among_the_sides_played(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-09",
        *heard_side(at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"),
        *heard_side(at="2026-09-05T20:06:29Z", until="2026-09-05T20:20:57Z", side=""),
        *heard_side(at="2026-09-05T20:24:08Z", until="2026-09-05T20:37:27Z", side=None),
    )

    assert read(tmp_path).plays[12345].sides_played == 3


def test_a_side_put_on_again_hours_later_is_another_play(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        *heard_side(at="2026-09-05T10:00:00Z", until="2026-09-05T10:20:00Z", side="A"),
        *heard_side(at="2026-09-05T21:00:00Z", until="2026-09-05T21:20:00Z", side="A"),
    )

    assert read(tmp_path).plays[12345].plays == 2


def test_before_leaves_out_the_play_still_going(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-09",
        *heard_side(at="2026-08-10T20:00:00Z", until="2026-08-10T20:20:00Z", side="A"),
        *heard_side(at="2026-08-10T20:21:00Z", until="2026-08-10T20:40:00Z", side="B"),
        *heard_side(at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"),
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
        *heard_side(at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"),
    )
    release_plays = read(tmp_path).plays[12345]

    assert release_plays.before(datetime(2026, 9, 6, 20, tzinfo=UTC)) == release_plays


def test_a_record_the_history_saw_only_tonight_has_nothing_before(
    tmp_path: Path,
) -> None:
    written(
        tmp_path,
        "2026-09",
        *heard_side(at="2026-09-05T19:52:01Z", until="2026-09-05T20:05:52Z", side="A"),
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
    release_id: int | bool | None = 12345,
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
