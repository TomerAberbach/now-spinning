from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .entries import Entry, Unknown, parse


def read(path: str | Path) -> Iterator[dict[str, Any]]:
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
    wanted = set(kinds)
    return [entry for entry in read(path) if entry.get("kind") in wanted]


@dataclass(frozen=True)
class Line:
    seq: int
    t: float
    entry: Entry | Unknown

    @classmethod
    def of(cls, raw: dict[str, Any]) -> Line:
        return cls(
            seq=int(raw.get("seq", 0)), t=float(raw.get("t", 0.0)), entry=parse(raw)
        )


def lines(path: str | Path) -> Iterator[Line]:
    return parsed(read(path))


def parsed(raws: Iterable[dict[str, Any]]) -> Iterator[Line]:
    return (Line.of(raw) for raw in raws)


@dataclass(frozen=True)
class Span:
    """``start_t`` is where the first block begins. A session stamps a
    ``levels`` entry after its last block, which :meth:`ending_at` converts,
    and an example stamps one before its first."""

    start_t: float
    block_ms: int
    dbfs: tuple[float, ...]

    @classmethod
    def ending_at(cls, t: float, block_ms: int, dbfs: tuple[float, ...]) -> Span:
        return cls(t - len(dbfs) * block_ms / 1000.0, block_ms, dbfs)


def trace(spans: Iterable[Span]) -> tuple[int, list[float]]:
    """Lay every span at its own start rather than after the one before it,
    because a session's trace has holes (nothing is measured while the loop
    waits on an identify response). A hole holds the level before it."""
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
