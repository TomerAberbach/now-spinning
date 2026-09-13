"""The wall clock, read in one place. Everything that takes a ``wall_clock``
defaults to this, and a replay passes its own clock at each of those."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)
