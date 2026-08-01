"""What an identification is, and the service that produces one.

The one thing every layer above shares about identification: a named recording
and where in it the needle was. Everything that consumes an identification
depends on this alone, so which service produced it stays inside the client
that talks to it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Identification:
    """A recording named from a clip, and where in it the clip fell.

    ``play_offset_ms`` is measured against the clip that was sent, so anything
    anchoring it in time must anchor to when that clip was captured.
    """

    title: str
    artist: str
    album: str | None
    fingerprint_id: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    score: float | None


class Identifier(Protocol):
    """The fingerprint service, as a caller uses it."""

    @property
    def cool_off_remaining_s(self) -> float:
        """Seconds until identification resumes; 0 when it isn't cooling off.

        The service is refusing us and no call will be made until this runs
        out, which a caller rationing identify attempts needs to know: an
        attempt spent here reaches nothing.
        """
        ...

    async def identify(self, wav_bytes: bytes, /) -> Identification | None: ...
