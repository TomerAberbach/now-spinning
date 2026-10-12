import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from now_spinning.history import read
from now_spinning.history.lines import write_fact
from now_spinning.playback import Fact, ReleaseInfo


def test_a_line_appended_after_a_torn_one_starts_its_own(tmp_path: Path) -> None:
    (tmp_path / "2026-08.jsonl").write_text('{"v": 1, "kind": "fact", "start')

    write_fact(tmp_path, RELEASE, FACT, AT)

    assert read(tmp_path).told_facts.group_told("g") == AT


def test_a_line_is_stamped_in_utc(tmp_path: Path) -> None:
    write_fact(tmp_path, RELEASE, FACT, AT.astimezone(timezone(timedelta(hours=2))))

    (text,) = (tmp_path / "2026-08.jsonl").read_text(encoding="utf-8").splitlines()

    assert json.loads(text)["started_at"] == "2026-08-08T21:30:00Z"


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)
RELEASE = ReleaseInfo(discogs_id=1, artist="Artist", title="Record", cover_image=None)
FACT = Fact(text="a sentence", shape="s", group="g")
