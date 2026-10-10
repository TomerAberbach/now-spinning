from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Recognized:
    identifications: tuple[Identification, ...]
    """In the service's own ranking, whose confidence measures the audio and not the
    collection."""

    def __post_init__(self) -> None:
        if not self.identifications:
            raise ValueError("a recognized clip has at least one identification")

    @property
    def best(self) -> Identification:
        return self.identifications[0]


@dataclass(frozen=True)
class Unrecognized: ...


@dataclass(frozen=True)
class ClipUnusable: ...


@dataclass(frozen=True)
class Refused:
    retry_after_s: float


@dataclass(frozen=True)
class Unreachable: ...


IdentifyOutcome = Recognized | Unrecognized | ClipUnusable | Refused | Unreachable


@dataclass(frozen=True)
class Identification:
    title: str
    artist: str
    album: str | None
    fingerprint_id: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    """How far into the identification the clip was, sample_end_ms into the clip, or at
    the clip's end where sample_end_ms is None."""
    confidence: float | None
    sample_end_ms: int | None = None

    def measured_at(self, clip_end: float, clip_s: float) -> float:
        """When ``play_offset_ms`` was measured, on the clip's time base.

        The identifier matched a region of the clip, so the end of the clip
        differs from the end of what matched.
        """
        if self.sample_end_ms is None:
            return clip_end
        return clip_end - (clip_s - self.sample_end_ms / 1000)


class Identifier(ABC):
    @abstractmethod
    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome: ...

    async def aclose(self) -> None:  # noqa: B027
        """Release whatever the identifier holds open. Holds nothing by default."""
