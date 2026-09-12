"""Read a journal back.

``read`` yields the lines as written, and ``lines`` yields each one parsed
into the entry type its ``kind`` declares. Unknown kinds are yielded like any
other: the schema grows, and a reader that understands three kinds should
still get those three out of a journal written by a later version.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .entries import Entry, Unknown, parse


def read(path: str | Path) -> Iterator[dict[str, Any]]:
    """Yield every entry in a journal, in file order.

    A truncated final line is skipped rather than raised on: a session killed
    mid-write still has a journal worth reading.
    """
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def of_kind(path: str | Path, *kinds: str) -> list[dict[str, Any]]:
    """Every entry of the given kinds, in file order."""
    wanted = set(kinds)
    return [entry for entry in read(path) if entry.get("kind") in wanted]


@dataclass(frozen=True)
class Line:
    """One journal line: its coordinates, and the entry it holds."""

    seq: int
    t: float
    entry: Entry | Unknown

    @classmethod
    def of(cls, raw: dict[str, Any]) -> Line:
        return cls(
            seq=int(raw.get("seq", 0)), t=float(raw.get("t", 0.0)), entry=parse(raw)
        )


def lines(path: str | Path) -> Iterator[Line]:
    """Yield every entry in a journal, parsed, in file order."""
    return parsed(read(path))


def parsed(raws: Iterable[dict[str, Any]]) -> Iterator[Line]:
    """Each line, parsed, in the order given."""
    return (Line.of(raw) for raw in raws)


# -- the level trace ----------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """The blocks one ``levels`` entry holds, and where they begin.

    Where they begin is the caller's to say. A session writes an entry after
    its last block, so its span ends at the entry's ``t``. An example writes
    one before its first, so its span starts there.
    """

    start_t: float
    block_ms: int
    dbfs: tuple[float, ...]

    @classmethod
    def ending_at(cls, t: float, block_ms: int, dbfs: tuple[float, ...]) -> Span:
        """The span of an entry a session wrote, at ``t``, after its last
        block."""
        return cls(t - len(dbfs) * block_ms / 1000.0, block_ms, dbfs)


def trace(spans: Iterable[Span]) -> tuple[int, list[float]]:
    """One trace at one resolution, from entries written at several.

    A session traces idle coarsely, so a journal's ``levels`` entries do not
    all cover the same span per value. Each contains its own ``block_ms``, and
    a coarse level holds for the blocks it stands in for, which is what the
    quiet it was measuring did.

    Each span is laid where it begins rather than after the one before it,
    because a session's trace has holes: the analysis loop measures nothing
    while it waits on an identify response, and none at all before it starts.
    Concatenating the entries would pull everything after a hole earlier than
    the entries around it, which are on the journal's own time. A hole is
    filled with the level before it: the needle was still where it was, and
    the missing seconds are the ones nothing was deciding anything about.
    """
    laid = list(spans)
    if not laid:
        return 100, []
    block_ms = min(span.block_ms for span in laid)
    block_s = block_ms / 1000.0

    def stride(span: Span) -> int:
        return max(1, round(span.block_ms / block_ms))

    def first(span: Span) -> int:
        return round(span.start_t / block_s)

    length = max(first(span) + len(span.dbfs) * stride(span) for span in laid)
    placed: list[float | None] = [None] * max(0, length)
    for span in laid:
        step = stride(span)
        start = first(span)
        for index, level in enumerate(span.dbfs):
            for offset in range(start + index * step, start + (index + 1) * step):
                if 0 <= offset < len(placed):
                    placed[offset] = level

    levels: list[float] = []
    held = next((level for level in placed if level is not None), None)
    if held is None:
        return block_ms, []
    for level in placed:
        held = level if level is not None else held
        levels.append(held)
    return block_ms, levels
