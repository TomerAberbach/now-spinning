from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from now_spinning import journal


@pytest.fixture(autouse=True)
def _restore_the_process_journal() -> Iterator[None]:
    yield
    journal.configure()


@pytest.fixture
def journal_file(tmp_path: Path) -> Path:
    journal.start(
        tmp_path,
        datetime(2026, 1, 1, tzinfo=UTC),
        keep=2,
        version="test",
        config={},
    )
    path = journal.path()
    assert path is not None
    return path
