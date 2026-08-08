"""What an identification is, and the service that produces one.

The one thing every layer above shares about identification: a named recording
and where in it the needle was. Everything that consumes an identification
depends on this alone, so which service produced it stays inside the client
that talks to it.

Asking can end five ways, and telling them apart is what lets a caller ration
its calls. A clip that matched nothing and a clip the service could not
fingerprint are both answers about the audio, and asking again with fresh
audio is the right response to either. A refusal is not about the audio at
all — a spent quota, a rotated key — so asking again with anything changes
nothing until it lifts. A call that never arrived is a third thing again.
Flattening these into one "no answer" is what makes attempts leak: one gets
counted against a call that reached no fingerprint at all.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Identification:
    """A recording named from a clip, and where in it the clip fell.

    ``play_offset_ms`` is the position the recording had reached by
    ``sample_end_ms`` into the clip. The service matches a region of the clip
    rather than all of it, and the region rarely runs to the last sample, so
    anchoring the offset to the clip's end instead moves the recording's start
    later by however much went unmatched. That is seconds, it varies per call,
    and it grows with the clip: a retry sends the whole ring buffer, where the
    unmatched tail has been measured at over five seconds.

    ``sample_end_ms`` is ``None`` from an identifier that does not report the
    region it matched, and the clip's end is then the closest anchor there is.
    """

    title: str
    artist: str
    album: str | None
    fingerprint_id: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    confidence: float | None
    sample_end_ms: int | None = None


@dataclass(frozen=True)
class Matched:
    """The clip was recognized, as one or more recordings.

    A fingerprint of a dozen seconds of vinyl often names several recordings
    of the same music: an original pressing, a compilation, and a cue titled
    something else on a deluxe edition. The service ranks them by its own
    confidence, which measures the audio and knows nothing about which
    records are on the shelf, so the ranking is kept rather than resolved
    here. Whoever owns a collection is what decides between them.

    ``identifications`` is never empty, and is in the order the service
    ranked them.
    """

    identifications: tuple[Identification, ...]

    def __post_init__(self) -> None:
        if not self.identifications:
            raise ValueError("a match names at least one recording")

    @property
    def best(self) -> Identification:
        """The recording the service was most confident of."""
        return self.identifications[0]


@dataclass(frozen=True)
class NoMatch:
    """The service answered, and nothing matched the clip."""


@dataclass(frozen=True)
class ClipUnusable:
    """The service could not fingerprint the clip.

    An answer about the audio, not about us: ours to fix with a fresh clip.
    """

    code: int


@dataclass(frozen=True)
class Refused:
    """The service will not serve us, and says so until ``retry_after_s``.

    A quota, a rate limit, a key that needs a human. Nothing about the clip,
    so a different clip does not help and the call should not be repeated
    until the wait is out.
    """

    code: int
    detail: str
    retry_after_s: float


@dataclass(frozen=True)
class Unreachable:
    """The call did not complete: the network, an HTTP status, a bad body."""

    error: str


IdentifyOutcome = Matched | NoMatch | ClipUnusable | Refused | Unreachable


class Identifier(ABC):
    """The fingerprint service, as a caller uses it."""

    @abstractmethod
    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome: ...

    @abstractmethod
    async def aclose(self) -> None:
        """Release whatever asking costs — a connection pool, a session.

        Part of the interface because something has to close it, and a caller
        that has to name the implementation to do so has learned which service
        it is talking to at the one point it was not supposed to.
        """
        ...
