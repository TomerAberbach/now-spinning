from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..files import stamp
from .files import SCHEMA, append
from .listens import Identity, release_document


@dataclass(frozen=True)
class Playback:
    started_at: datetime
    ended_at: datetime
    identity: Identity | None
    listens: int
    ended_side: bool


def write(directory: Path, playback: Playback) -> Path:
    identity = playback.identity
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": KIND,
            "started_at": stamp(playback.started_at),
            "ended_at": stamp(playback.ended_at),
            "release": identity and release_document(identity),
            "side": identity and identity.track.side,
            "listens": playback.listens,
            "ended_side": playback.ended_side,
        },
        at=playback.started_at,
    )


KIND = "playback"
