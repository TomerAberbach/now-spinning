"""Cache writes that survive losing power partway through."""

import json
from pathlib import Path
from typing import Any

import pytest

from record_keeper.catalog.cachefile import write_json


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

    monkeypatch.setattr("record_keeper.catalog.cachefile.os.replace", _die)
    with pytest.raises(OSError):
        write_json(path, {"releases": [4, 5, 6]})

    assert json.loads(path.read_text(encoding="utf-8")) == {"releases": [1, 2, 3]}
