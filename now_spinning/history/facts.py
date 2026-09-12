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

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from ..collection.release import Release
from .files import SCHEMA, append, release_field, stamp


def write(
    directory: Path,
    release: Release,
    *,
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
            "release": release_field(release.discogs_id, release.artist, release.title),
            "fact": {"text": text, "shape": shape, "group": group},
        },
        at=at,
    )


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
