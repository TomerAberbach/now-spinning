from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..playback import IdentifiedAs, ReleaseInfo, TrackInfo


@dataclass(frozen=True)
class Identity:
    release: ReleaseInfo
    track: TrackInfo
    fingerprint: bool
    title_similarity: float | None


@dataclass(frozen=True)
class Listen:
    started_at: datetime
    ended_at: datetime
    identity: Identity | None
    corrected: bool
    """The start came from a re-identification, a segue the overrun check caught or an
    arbitration, rather than from a detected gap, or the line was named after it was
    written."""
    ended_side: bool
    identified_as: IdentifiedAs | None = None
    """Kept once the listen is named, as what it was named on."""

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


@dataclass(frozen=True)
class Playback:
    started_at: datetime
    ended_at: datetime
    identity: Identity | None
    listens: int
    ended_side: bool
