from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .entries import Entry, Unknown, parse


def of_kind(path: str | Path, *kinds: str) -> list[dict[str, Any]]:
    wanted = set(kinds)
    return [raw for raw in read(path) if raw.get("kind") in wanted]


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


def parsed(raws: Iterable[dict[str, Any]]) -> Iterator[Line]:
    return (Line.of(raw) for raw in raws)


@dataclass(frozen=True)
class LevelRun:
    start_t: float
    """Where the first block begins. A live process stamps a levels entry after its
    last block, which ending_at converts, and an example stamps one before its
    first."""
    block_ms: int
    dbfs: tuple[float, ...]

    @classmethod
    def ending_at(cls, t: float, block_ms: int, dbfs: tuple[float, ...]) -> LevelRun:
        return cls(t - len(dbfs) * block_ms / 1000.0, block_ms, dbfs)


def trace(runs: Iterable[LevelRun]) -> tuple[int, list[float]]:
    """Lay every run at its own start rather than after the one before it,
    because a live process's trace has holes. Nothing is measured while the loop
    waits on the identifier. A hole holds the level before it."""
    laid = list(runs)
    if not laid:
        return 100, []
    block_ms = min(run.block_ms for run in laid)
    return block_ms, _holes_filled(_placed(laid, block_ms))


def _placed(laid: list[LevelRun], block_ms: int) -> list[float | None]:
    """One slot per block of ``block_ms``, holding the level a run put there, or
    None for a hole."""
    block_s = block_ms / 1000.0

    def stride(run: LevelRun) -> int:
        return max(1, round(run.block_ms / block_ms))

    def first(run: LevelRun) -> int:
        return round(run.start_t / block_s)

    length = max(first(run) + len(run.dbfs) * stride(run) for run in laid)
    placed: list[float | None] = [None] * max(0, length)
    for run in laid:
        step = stride(run)
        start = first(run)
        for index, level in enumerate(run.dbfs):
            for offset in range(start + index * step, start + (index + 1) * step):
                if 0 <= offset < len(placed):
                    placed[offset] = level
    return placed


def _holes_filled(placed: list[float | None]) -> list[float]:
    """Each hole filled with the level before it, and a leading hole with the
    first level. Empty when every slot is a hole."""
    levels: list[float] = []
    held = next((level for level in placed if level is not None), None)
    if held is None:
        return []
    for level in placed:
        held = level if level is not None else held
        levels.append(held)
    return levels
