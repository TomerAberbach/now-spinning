"""The line a fact leaves in the history.

What was said at the end of a side is part of the account of the session,
and it is also the only thing that stops the same sentence being said every
time a record goes on: a fact repeats until something remembers it was
already told.

The line records the shape and the group rather than the sentence alone.
The sentence is what someone read; the shape and the group are what the
ranking needs back, and a catalog whose wording changes must not look like
a different fact to the thing avoiding repeats.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from .files import SCHEMA, append, stamp


def write(
    directory: Path,
    *,
    release_id: int,
    text: str,
    shape: str,
    group: str,
    at: datetime,
) -> Path:
    """Record what a side ending was said to be worth."""
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": "fact",
            "started_at": stamp(at),
            "release": {"discogs_id": release_id},
            "fact": {"text": text, "shape": shape, "group": group},
        },
        at=at,
    )


def read_told(directory: Path) -> Told:
    """What has been said before, as the two questions asked of it."""
    shapes: dict[tuple[int, str], datetime] = {}
    groups: dict[str, datetime] = {}
    for line in _lines(directory):
        if line.get("kind") != "fact":
            continue
        at = _moment(line.get("started_at"))
        fact = line.get("fact")
        release = line.get("release")
        if at is None or not isinstance(fact, dict) or not isinstance(release, dict):
            continue
        shape = cast("dict[str, Any]", fact).get("shape")
        group = cast("dict[str, Any]", fact).get("group")
        release_id = cast("dict[str, Any]", release).get("discogs_id")
        if isinstance(shape, str) and isinstance(release_id, int):
            key = (release_id, shape)
            shapes[key] = max(at, shapes.get(key, at))
        if isinstance(group, str):
            groups[group] = max(at, groups.get(group, at))
    return Told(shapes=shapes, groups=groups)


class Told:
    """Which facts have been said, and when.

    Two questions, because they are avoided differently. A shape said about
    one record should not be said about that record again for a long while,
    and it says nothing about the same shape on a different record. A group
    used a moment ago should stand aside for another group whatever record
    it was about, which is what keeps the side just played from being
    talked about twice running while the side ahead goes unmentioned.
    """

    def __init__(
        self,
        shapes: Mapping[tuple[int, str], datetime],
        groups: Mapping[str, datetime],
    ):
        self._shapes = shapes
        self._groups = groups

    def shape_told(self, release_id: int, shape: str) -> datetime | None:
        return self._shapes.get((release_id, shape))

    def group_told(self, group: str) -> datetime | None:
        return self._groups.get(group)


def _lines(directory: Path) -> Iterator[dict[str, Any]]:
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.jsonl")):
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(line, dict):
                yield line


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
