from __future__ import annotations

import json
import sys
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
    return block_ms, lay(laid, block_ms, range(sys.maxsize))


def lay(runs: Iterable[LevelRun], block_ms: int, blocks: range) -> list[float]:
    """The levels of ``blocks``, counted in blocks of ``block_ms`` from 0, as
    :func:`trace` lays them. Shorter than ``blocks`` where the runs end first.

    A run outside ``blocks`` matters only beside them: the nearest one before
    fills a leading hole, and one after keeps a trailing hole from being cut."""
    block_s = block_ms / 1000.0
    placed: dict[int, float] = {}
    held: float | None = None
    held_at = -1
    end = 0
    for run in runs:
        step = max(1, round(run.block_ms / block_ms))
        first = round(run.start_t / block_s)
        run_end = first + len(run.dbfs) * step
        end = max(end, run_end)
        if run.dbfs and run_end <= blocks.start:
            if run_end - 1 >= held_at:
                held, held_at = run.dbfs[-1], run_end - 1
            continue
        if first >= blocks.stop:
            continue
        for index, level in enumerate(run.dbfs):
            for block in range(first + index * step, first + (index + 1) * step):
                if block in blocks:
                    placed[block] = level
                elif held_at <= block < blocks.start:
                    held, held_at = level, block
    if held is None:
        held = next((placed[block] for block in sorted(placed)), None)
    if held is None:
        return []
    levels: list[float] = []
    for block in range(blocks.start, min(blocks.stop, end)):
        held = placed.get(block, held)
        levels.append(held)
    return levels
