"""What every test in the suite gets, whether it asks or not.

The journal is a process-wide install, so a test that points it somewhere
leaves it pointing there for whatever runs next. Restoring it after each test
is the sort of thing every module had been remembering to do for itself.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from record_keeper import journal


@pytest.fixture(autouse=True)
def _restore_the_process_journal() -> Iterator[None]:
    yield
    journal.configure()


@pytest.fixture
def journal_file(tmp_path: Path) -> Path:
    """Point the process journal at a file, and say which one it opened."""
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
