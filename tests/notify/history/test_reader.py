"""Reading a listening history back: what it says, and what it can't."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from now_spinning.notify.history import read

AT = datetime(2026, 8, 8, 20, 14, 0, tzinfo=UTC)


def played(
    *, at: str, release_id: int | None = 12345, side: str | None = None
) -> dict[str, Any]:
    """A playback line: one time a record went on."""
    release = None if release_id is None else {"discogs_id": release_id}
    return {
        "v": 1,
        "kind": "playback",
        "started_at": at,
        "release": release,
        "side": side,
    }


def listen(*, at: str, release_id: int | None = 12345) -> dict[str, Any]:
    """A listen line: one track of one of those playbacks."""
    release = None if release_id is None else {"discogs_id": release_id}
    return {"v": 1, "kind": "listen", "started_at": at, "release": release}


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


def test_an_unwritten_history_is_empty_rather_than_missing(tmp_path: Path) -> None:
    """A fresh install has played nothing, which is an answer."""
    history = read(tmp_path / "history")

    assert history.began_at is None
    assert history.records == {}


def test_a_record_is_last_played_when_it_last_went_on(tmp_path: Path) -> None:
    written(
        tmp_path,
        "2026-07",
        played(at="2026-07-02T20:00:00Z"),
        played(at="2026-07-09T21:00:00Z"),
    )

    history = read(tmp_path)

    assert history.last_played(12345) == datetime(2026, 7, 9, 21, tzinfo=UTC)
    assert history.records[12345].playbacks == 2


def test_a_record_the_history_never_saw_was_played_at_no_moment(
    tmp_path: Path,
) -> None:
    written(tmp_path, "2026-07", played(at="2026-07-02T20:00:00Z"))

    history = read(tmp_path)

    assert history.last_played(999) is None


def test_months_are_read_together(tmp_path: Path) -> None:
    written(tmp_path, "2026-07", played(at="2026-07-31T20:00:00Z"))
    written(tmp_path, "2026-08", played(at="2026-08-01T20:00:00Z", release_id=999))

    history = read(tmp_path)

    assert set(history.records) == {12345, 999}


def test_the_history_begins_at_the_earliest_thing_it_holds(tmp_path: Path) -> None:
    """What it knows nothing before, which is what a record with no line of
    its own is measured against."""
    written(
        tmp_path,
        "2026-07",
        played(at="2026-07-04T09:00:00Z", release_id=None),
        listen(at="2026-07-04T09:02:00Z"),
    )

    history = read(tmp_path)

    assert history.began_at == datetime(2026, 7, 4, 9, tzinfo=UTC)


def test_a_side_nothing_identified_dates_the_history_and_nothing_else(
    tmp_path: Path,
) -> None:
    written(tmp_path, "2026-07", played(at="2026-07-04T09:00:00Z", release_id=None))

    history = read(tmp_path)

    assert history.began_at == datetime(2026, 7, 4, 9, tzinfo=UTC)
    assert history.records == {}


def test_a_torn_last_line_costs_the_line_and_not_the_archive(
    tmp_path: Path,
) -> None:
    """The Pi loses power when its plug is pulled, and the line being
    appended is what a reader finds half of."""
    written(
        tmp_path,
        "2026-07",
        played(at="2026-07-02T20:00:00Z"),
        '{"v": 1, "kind": "playback", "started_a',
    )

    history = read(tmp_path)

    assert history.records[12345].playbacks == 1


def test_a_record_is_counted_once_a_side_rather_than_once_a_track(
    tmp_path: Path,
) -> None:
    """Counting the tracks answers how many a record has as much as how
    often it goes on, and everything asked here is the second question."""
    written(
        tmp_path,
        "2026-07",
        played(at="2026-07-02T20:00:00Z", side="A"),
        listen(at="2026-07-02T20:01:00Z"),
        listen(at="2026-07-02T20:06:00Z"),
        listen(at="2026-07-02T20:12:00Z"),
    )

    history = read(tmp_path)

    assert history.records[12345].playbacks == 1
    assert history.records[12345].on_side("A") == (
        datetime(2026, 7, 2, 20, tzinfo=UTC),
    )
