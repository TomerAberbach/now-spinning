import asyncio
import selectors
import tempfile
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from now_spinning import journal


class _SparsePollSelector(selectors.DefaultSelector):
    """Asks the kernel on one zero-timeout poll in `_POLL_EVERY`. A replay yields to
    the loop several times a block, and each turn polls with a zero timeout, so a
    syscall per turn dominates the suite. A blocking poll always reaches the kernel,
    and timers run regardless, so a skipped poll only delays a ready descriptor by a
    few turns."""

    _POLL_EVERY = 64

    def __init__(self) -> None:
        super().__init__()
        self._skipped = 0

    def select(
        self, timeout: float | None = None
    ) -> list[tuple[selectors.SelectorKey, int]]:
        if timeout is not None and timeout <= 0:
            self._skipped += 1
            if self._skipped < self._POLL_EVERY:
                return []
            self._skipped = 0
        return super().select(timeout)


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    return {"sparse_poll": lambda: asyncio.SelectorEventLoop(_SparsePollSelector())}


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
