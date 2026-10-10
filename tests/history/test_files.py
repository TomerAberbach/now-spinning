import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from now_spinning.history import read
from now_spinning.history.facts import write
from now_spinning.history.files import stamp
from tests.facts.releases import release


def test_a_line_appended_after_a_torn_one_starts_its_own(tmp_path: Path) -> None:
    (tmp_path / "2026-08.jsonl").write_text('{"v": 1, "kind": "fact", "start')

    write(tmp_path, release(1), text="a sentence", shape="s", group="g", at=AT)

    assert read(tmp_path).told_facts.group_told("g") == AT


def test_a_moment_is_stamped_in_utc() -> None:
    at = datetime(2026, 8, 8, 22, 30, tzinfo=timezone(timedelta(hours=2)))

    assert stamp(at) == "2026-08-08T20:30:00Z"


def test_a_moment_with_no_offset_is_stamped_as_utc() -> None:
    assert stamp(datetime(2026, 8, 8, 20, 30)) == "2026-08-08T20:30:00Z"


def test_a_line_is_stamped_in_utc(tmp_path: Path) -> None:
    write(
        tmp_path,
        release(1),
        text="a sentence",
        shape="s",
        group="g",
        at=AT.astimezone(timezone(timedelta(hours=2))),
    )

    (text,) = (tmp_path / "2026-08.jsonl").read_text(encoding="utf-8").splitlines()

    assert json.loads(text)["started_at"] == "2026-08-08T21:30:00Z"


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)
