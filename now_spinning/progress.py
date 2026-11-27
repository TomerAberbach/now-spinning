from __future__ import annotations

from collections.abc import Callable

Report = Callable[[int, int | None], None]
"""Told how many of how many are done. The second is None where it isn't known."""


def unreported(_done: int, _total: int | None) -> None: ...
