"""The line a playback leaves in the history.

One side, from the needle drop to the return to idle. It is written even
when nothing on the record could be identified, the case a listen cannot
cover, so a side nothing named is still counted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .files import SCHEMA, append, stamp
from .listens import Identity, release

KIND = "playback"


@dataclass(frozen=True)
class Playback:
    """A side played through to a moment: what one line records."""

    started_at: datetime
    ended_at: datetime
    # The last track named while the side played, or None where nothing was.
    identity: Identity | None
    # How many listens the side held.
    listens: int
    # Whether the side played out, as against the needle being lifted.
    ended_side: bool


def write(directory: Path, playback: Playback) -> Path:
    """Record one side played, in the month it started."""
    identity = playback.identity
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": KIND,
            "started_at": stamp(playback.started_at),
            "ended_at": stamp(playback.ended_at),
            "release": identity and release(identity),
            "side": identity and identity.side,
            "listens": playback.listens,
            "ended_side": playback.ended_side,
        },
        at=playback.started_at,
    )
