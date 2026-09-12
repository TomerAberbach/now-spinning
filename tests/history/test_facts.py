"""What the history remembers about the facts it has already told."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.history import Told, read
from now_spinning.history.facts import write
from tests.facts.shelf import release


def _told(directory: Path) -> Told:
    """What the archive says has already been said, from one read of it."""
    return read(directory).told


def _lines(directory: Path) -> list[str]:
    return [
        text
        for path in sorted(directory.glob("*.jsonl"))
        for text in path.read_text(encoding="utf-8").splitlines()
    ]


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)


def a_fact(
    directory: Path,
    *,
    release_id: int = 1,
    shape: str = "reprise_ahead",
    group: str = "ahead",
    at: datetime = AT,
) -> None:
    write(
        directory,
        release(release_id),
        text="a sentence",
        shape=shape,
        group=group,
        at=at,
    )


def test_a_shape_told_about_a_record_is_read_back_against_that_record(
    tmp_path: Path,
) -> None:
    a_fact(tmp_path, release_id=1, shape="reprise_ahead")

    told = _told(tmp_path)

    assert told.shape_told(1, "reprise_ahead") == AT
    assert told.shape_told(2, "reprise_ahead") is None


def test_a_group_is_remembered_whatever_record_it_was_about(tmp_path: Path) -> None:
    """A group used a moment ago should stand aside for another group
    however the shelf moved on."""
    a_fact(tmp_path, release_id=1, group="ahead")

    assert _told(tmp_path).group_told("ahead") == AT


def test_the_latest_telling_is_the_one_remembered(tmp_path: Path) -> None:
    later = AT + timedelta(days=30)
    a_fact(tmp_path, at=AT)
    a_fact(tmp_path, at=later)

    assert _told(tmp_path).shape_told(1, "reprise_ahead") == later


def test_a_history_holding_no_facts_remembers_none(tmp_path: Path) -> None:
    assert _told(tmp_path).group_told("ahead") is None


def test_a_fact_line_names_the_record_the_way_every_line_does(tmp_path: Path) -> None:
    a_fact(tmp_path, release_id=7)

    (line,) = [json.loads(text) for text in _lines(tmp_path)]

    assert line["release"] == {"discogs_id": 7, "artist": "Artist", "title": "Record 7"}
