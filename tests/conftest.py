import tempfile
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
def short_tmp_path() -> Iterator[Path]:
    # A unix socket path is capped near 100 bytes, which pytest's tmp_path exceeds.
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        yield Path(directory)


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
