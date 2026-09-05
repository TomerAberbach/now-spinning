"""Timing a track as it plays, toward an observed duration.

A span runs from where an identification put a track's start to where the track
ended: the next track's own anchored start where a fingerprint found it, and the
quiet that ended the side's music where the playhead advanced across a gap.
Neither end anchor is the resume, because the silence between two tracks is on
neither of them and a published duration counts it on neither.

Only a span anchored by a fingerprint is worth keeping:
a local advance's anchor is the moment a resume was detected, which is as
early or as late as the gap rules happened to be, while a play offset places
the start against the audio itself. And only a span closed by the following
track measured one track, since the playhead skipping ahead means whatever
played in between went unidentified inside it.

What comes of one is written to the collection, which decides what to do with
it. Nothing here reads the playhead or the clock; the caller passes both the
context and the anchors, since only the caller knows which of them a given
moment is.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Collection
from ..collection.release import TrackRef
from ..journal import entries
from .playhead import NowPlaying

# A same-track re-seed may sharpen the start anchor a little (play offsets are
# noisy by seconds). Moving it further means a capped or wrong-edit offset, and
# nothing the span measures can be trusted.
_ANCHOR_DRIFT_S = 10.0
# The length range a real side's track falls in. Outside it the span measured
# something else. A tracklist that publishes a shorter track lowers the
# floor to half of what it publishes: a 22-second intro measured at 22
# seconds is the track, and the floor is for a track nothing vouches for.
_MIN_PLAUSIBLE_TRACK_S = 30.0
_MAX_PLAUSIBLE_TRACK_S = 40.0 * 60.0


@dataclass
class _PlaySpan:
    """One track's playback being measured for an observed duration."""

    ref: TrackRef
    position: str
    started_at: float
    # whether started_at came from an identification's play offset
    anchored_by_fingerprint: bool
    # what the tracklist publishes for the track, where it publishes one
    published_ms: int | None

    @property
    def plausible_range_ms(self) -> tuple[int, int]:
        floor = _MIN_PLAUSIBLE_TRACK_S * 1000
        if self.published_ms is not None:
            floor = min(floor, self.published_ms / 2)
        return int(floor), int(_MAX_PLAUSIBLE_TRACK_S * 1000)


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
            ref=now_playing.release.ref(now_playing.track),
            position=now_playing.track.position,
            started_at=now_playing.started_at,
            anchored_by_fingerprint=now_playing.fingerprint_id is not None,
            published_ms=(
                None if now_playing.duration_seeded else now_playing.track.duration_ms
            ),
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

    def finish_at(self, end_anchor: float | None, ending: TrackRef | None) -> None:
        """Close the span at ``end_anchor``, where ``ending`` starts.

        A duration is measured only where ``ending`` is the track after the
        one being timed. Anywhere else, tracks played inside the span without
        being identified, and what it measured is their playing time as well
        as its own: a side whose sung tracks all failed to match measured
        three tracks at two to five times their real length, and cached them
        as durations to trust on the next play.
        """
        span = self._span
        self._span = None
        if span is None:
            return
        if end_anchor is None:
            _discarded(span, "no_boundary")
            return
        if not span.anchored_by_fingerprint:
            _discarded(span, "unanchored")
            return
        if ending != span.ref.successor():
            _discarded(span, "not_the_next_track")
            return
        observed_ms = int((end_anchor - span.started_at) * 1000)
        shortest, longest = span.plausible_range_ms
        if not shortest <= observed_ms <= longest:
            _discarded(span, "implausible", observed_ms)
            return
        self._collection.observe_duration(
            span.ref.release_id, span.position, observed_ms
        )

    def discard(self) -> None:
        """Abandon the span unmeasured, because its end anchor can't be trusted."""
        span, self._span = self._span, None
        if span is not None:
            _discarded(span, "no_boundary")


def _discarded(span: _PlaySpan, reason: str, observed_ms: int | None = None) -> None:
    journal.write(
        entries.DurationDiscarded(
            position=span.position, reason=reason, observed_ms=observed_ms
        )
    )
