from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace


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
    release_title: str | None
    fingerprint_id: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    """How far into the identification the clip was, clip_end_ms into the clip, or at
    the clip's end where clip_end_ms is None."""
    confidence: float | None
    clip_end_ms: int | None = None

    def measured_at(self, clip_end: float, clip_s: float) -> float:
        """When ``play_offset_ms`` was measured, on the clip's time base.

        The identifier matched a region of the clip, so the end of the clip
        differs from the end of what matched.
        """
        if self.clip_end_ms is None:
            return clip_end
        return clip_end - (clip_s - self.clip_end_ms / 1000)

    def as_played(self, stretch: float) -> Identification:
        """The identification of a clip sent ``stretch`` times as long as the
        audio it was made from, with its times in that audio.

        A stretched clip matched where the identifier's copy plays at the
        stretched speed, so the copy's times are the stretched clip's times.
        """
        if stretch == 1.0:
            return self
        return replace(
            self,
            duration_ms=_as_played(self.duration_ms, stretch),
            play_offset_ms=_as_played(self.play_offset_ms, stretch),
            clip_end_ms=_as_played(self.clip_end_ms, stretch),
        )


def _as_played(ms: int | None, stretch: float) -> int | None:
    return None if ms is None else round(ms / stretch)


class Identifier(ABC):
    @abstractmethod
    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome: ...

    async def aclose(self) -> None:  # noqa: B027
        """Release whatever the identifier holds open. Holds nothing by default."""
