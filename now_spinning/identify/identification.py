from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Recognized:
    """``identifications`` is in the service's own ranking, whose confidence
    measures the audio and not the collection."""

    identifications: tuple[Identification, ...]

    def __post_init__(self) -> None:
        if not self.identifications:
            raise ValueError("a match names at least one recording")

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
    """``play_offset_ms`` is where the recording had reached ``sample_end_ms``
    into the clip, or at the clip's end where ``sample_end_ms`` is None."""

    title: str
    artist: str
    album: str | None
    fingerprint_id: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    confidence: float | None
    sample_end_ms: int | None = None


class Identifier(ABC):
    @abstractmethod
    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome: ...

    async def aclose(self) -> None:  # noqa: B027
        """Release whatever the identifier holds open. Holds nothing by default."""
