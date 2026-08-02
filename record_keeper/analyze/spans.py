"""Timing a track as it plays, toward an observed duration.

A span runs from where an identification put a track's start to where the next
track's start lands. Only a span anchored by a fingerprint is worth keeping:
a local advance's anchor is the moment a resume was detected, which is as
early or as late as the gap rules happened to be, while a play offset places
the start against the audio itself.

What comes of one is written to the collection, which decides what to do with
it. Nothing here reads the playhead or the clock; the caller passes both the
context and the anchors, since only the caller knows which of them a given
moment is.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..collection.collection import Collection
from .playhead import NowPlaying

# A same-track re-seed may sharpen the start anchor a little (play offsets are
# noisy by seconds). Moving it further means a capped or wrong-edit offset, and
# nothing the span measures can be trusted.
_ANCHOR_DRIFT_S = 10.0
# The length range a real side's track falls in. Outside it the span measured
# something else.
_MIN_PLAUSIBLE_TRACK_S = 30.0
_MAX_PLAUSIBLE_TRACK_S = 40.0 * 60.0


@dataclass
class _PlaySpan:
    """One track's playback being measured for an observed duration."""

    release_id: int
    position: str
    started_at: float
    # whether started_at came from an identification's play offset
    anchored_by_fingerprint: bool


class DurationObserver:
    """The track currently being timed, and what its measurement comes to."""

    def __init__(self, collection: Collection):
        self._collection = collection
        self._span: _PlaySpan | None = None

    def start(self, now_playing: NowPlaying | None) -> None:
        """Start timing the track the playhead now holds."""
        if now_playing is None:
            self._span = None
            return
        self._span = _PlaySpan(
            release_id=now_playing.release.discogs_id,
            position=now_playing.track.position,
            started_at=now_playing.started_at,
            anchored_by_fingerprint=now_playing.fingerprint_id is not None,
        )

    def reanchor(self, now_playing: NowPlaying | None) -> None:
        """A same-track re-seed moved the start anchor: adopt or distrust it."""
        span = self._span
        if span is None or now_playing is None:
            return
        drift = abs(now_playing.started_at - span.started_at)
        if drift > _ANCHOR_DRIFT_S:
            span.anchored_by_fingerprint = False
        elif not span.anchored_by_fingerprint:
            # A local advance's rough anchor, confirmed and sharpened by a
            # fingerprint.
            span.started_at = now_playing.started_at
            span.anchored_by_fingerprint = True

    def finish_at(self, end_anchor: float | None) -> None:
        """Close the span at ``end_anchor`` and report what it measured."""
        span = self._span
        self._span = None
        if span is None or end_anchor is None or not span.anchored_by_fingerprint:
            return
        observed_s = end_anchor - span.started_at
        if not (_MIN_PLAUSIBLE_TRACK_S <= observed_s <= _MAX_PLAUSIBLE_TRACK_S):
            return
        self._collection.observe_duration(
            span.release_id, span.position, int(observed_s * 1000)
        )

    def discard(self) -> None:
        """Abandon the span unmeasured, because its end anchor can't be trusted."""
        self._span = None
