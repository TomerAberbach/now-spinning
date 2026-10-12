import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from now_spinning.files import integer, moment, stamp, write_json


def test_written_payload_reads_back(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"

    write_json(path, {"releases": [1, 2, 3]})

    assert json.loads(path.read_text(encoding="utf-8")) == {"releases": [1, 2, 3]}


def test_a_write_that_dies_partway_leaves_the_previous_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cache.json"
    write_json(path, {"releases": [1, 2, 3]})

    def _die(*args: Any, **kwargs: Any) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr("now_spinning.files.os.replace", _die)
    with pytest.raises(OSError):
        write_json(path, {"releases": [4, 5, 6]})

    assert json.loads(path.read_text(encoding="utf-8")) == {"releases": [1, 2, 3]}


def test_a_moment_reads_an_iso_stamp_and_nothing_else() -> None:
    assert moment("2025-12-31T17:54:39+00:00") == datetime(
        2025, 12, 31, 17, 54, 39, tzinfo=UTC
    )
    assert moment("2025-12-31T17:54:39Z") == datetime(
        2025, 12, 31, 17, 54, 39, tzinfo=UTC
    )
    assert moment("2025-12-31T17:54:39") == datetime(
        2025, 12, 31, 17, 54, 39, tzinfo=UTC
    )
    assert moment("last Tuesday") is None
    assert moment(None) is None
    assert moment(1_700_000_000) is None


def test_an_integer_is_never_a_boolean() -> None:
    assert integer(3) == 3
    assert integer(True) is None
    assert integer(3.0) is None


def test_a_moment_is_stamped_in_utc() -> None:
    at = datetime(2026, 8, 8, 22, 30, tzinfo=timezone(timedelta(hours=2)))

    assert stamp(at) == "2026-08-08T20:30:00Z"


def test_a_moment_with_no_offset_is_stamped_as_utc() -> None:
    assert stamp(datetime(2026, 8, 8, 20, 30)) == "2026-08-08T20:30:00Z"
