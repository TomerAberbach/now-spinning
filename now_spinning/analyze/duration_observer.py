from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .. import journal
from ..collection.collection import Collection
from ..collection.release import TrackRef
from ..journal import entries
from .playhead import NowPlaying


class DurationObserver:
    def __init__(self, collection: Collection):
        self._collection = collection
        self._span: _TrackSpan | None = None

    def start(
        self,
        now_playing: NowPlaying | None,
        *,
        quiet_before_at: float | None = None,
        music_since: float | None = None,
    ) -> None:
        """``quiet_before_at`` is when the track before went quiet, where a
        gap separates the two. ``music_since`` is where the music the track
        started with began, where a lead-in came before it."""
        if now_playing is None:
            self._span = None
            return
        self._span = _TrackSpan(
            track_ref=now_playing.release.ref(now_playing.track),
            position=now_playing.track.position,
            started_at=at_the_music(now_playing.started_at, music_since),
            music_since=music_since,
            anchored_by_fingerprint=now_playing.fingerprint_id is not None
            and not _before_quiet(now_playing.started_at, quiet_before_at),
            published_ms=now_playing.track.duration_ms,
            last_of_side=_last_of_side(now_playing),
            quiet_before_at=quiet_before_at,
        )

    def reanchor(self, now_playing: NowPlaying | None) -> None:
        span = self._span
        if span is None or now_playing is None:
            return
        started_at = at_the_music(now_playing.started_at, span.music_since)
        drift = abs(started_at - span.started_at)
        if drift > _ANCHOR_DRIFT_S:
            span.anchored_by_fingerprint = False
        elif not span.anchored_by_fingerprint and not _before_quiet(
            started_at, span.quiet_before_at
        ):
            span.started_at = started_at
            span.anchored_by_fingerprint = True

    def finish_at(
        self,
        end_anchor: float,
        ending_track_ref: TrackRef | None,
        *,
        quiet_at: float | None = None,
    ) -> None:
        """``quiet_at`` is when the track went quiet, where a gap ended it.
        An ``end_anchor`` well before it is another edit's offset."""
        span = self._span
        self._span = None
        if span is None:
            return
        if span.last_of_side:
            _discarded(span, SpanDiscardReason.LAST_OF_SIDE)
            return
        if not span.anchored_by_fingerprint:
            _discarded(span, SpanDiscardReason.UNANCHORED)
            return
        if ending_track_ref != span.track_ref.successor():
            _discarded(span, SpanDiscardReason.NOT_THE_NEXT_TRACK)
            return
        if _before_quiet(end_anchor, quiet_at):
            _discarded(span, SpanDiscardReason.ANCHOR_BEFORE_QUIET)
            return
        observed_ms = int((end_anchor - span.started_at) * 1000)
        shortest, longest = span.plausible_range_ms
        if not shortest <= observed_ms <= longest:
            _discarded(span, SpanDiscardReason.IMPLAUSIBLE, observed_ms)
            return
        journal.write(
            entries.DurationObserved(
                release_id=span.track_ref.release_id,
                position=span.position,
                observed_ms=observed_ms,
                started_t=journal.elapsed(span.started_at),
                ended_t=journal.elapsed(end_anchor),
            )
        )
        self._collection.observe_duration(
            span.track_ref.release_id, span.position, observed_ms
        )

    def discard(self) -> None:
        span, self._span = self._span, None
        if span is None:
            return
        _discarded(
            span,
            SpanDiscardReason.LAST_OF_SIDE
            if span.last_of_side
            else SpanDiscardReason.NO_BOUNDARY,
        )


def at_the_music(anchor: float, music_since: float | None) -> float:
    """An anchor shortly before the music it came with is the lead-in of the
    recording the identifier holds, so the track starts at the music. One far
    before it is a drop partway into the track, and stands."""
    if music_since is not None and 0 < music_since - anchor <= _MAX_LEAD_IN_S:
        return music_since
    return anchor


_MAX_LEAD_IN_S = 5.0
"""Longer than the second or three of silence a reference recording opens with, and
shorter than any drop partway into a track worth timing."""


@dataclass
class _TrackSpan:
    track_ref: TrackRef
    position: str
    started_at: float
    music_since: float | None
    """The music the track started with, where a lead-in came before it. Every
    anchor of the track is moved to it alike."""
    anchored_by_fingerprint: bool
    published_ms: int | None
    last_of_side: bool
    """A side's last track ends in the run-out, whose anchors under-measure a fade, so
    its span is never observed however it closes."""
    quiet_before_at: float | None
    """When the track before this one went quiet. An anchor well before it is
    contradicted by the level trace, which shows that track still playing, so it is
    another edit's offset and pins nothing."""

    @property
    def plausible_range_ms(self) -> tuple[int, int]:
        floor = _MIN_PLAUSIBLE_TRACK_S * 1000
        if self.published_ms is not None:
            # A 22-second intro measured at 22 seconds is the track. The
            # floor is for a track nothing vouches for.
            floor = min(floor, self.published_ms / 2)
        return int(floor), int(_MAX_PLAUSIBLE_TRACK_S * 1000)


# The lengths a side's track falls in. Outside them the span measured
# something else.
_MIN_PLAUSIBLE_TRACK_S = 30.0
_MAX_PLAUSIBLE_TRACK_S = 40.0 * 60.0


def _before_quiet(anchor: float, quiet_at: float | None) -> bool:
    """Whether ``anchor`` falls before the quiet by more than an offset's
    noise: the track before was still playing then."""
    return quiet_at is not None and anchor < quiet_at - _ANCHOR_DRIFT_S


_ANCHOR_DRIFT_S = 10.0
"""Play offsets are noisy by seconds. A re-seed moving the anchor further than this is a
capped or wrong-edit offset."""


def _last_of_side(now_playing: NowPlaying) -> bool:
    next_track = now_playing.release.track_after(now_playing.track)
    return next_track is None or next_track.side != now_playing.track.side


class SpanDiscardReason(StrEnum):
    UNANCHORED = "unanchored"
    ANCHOR_BEFORE_QUIET = "anchor_before_quiet"
    NOT_THE_NEXT_TRACK = "not_the_next_track"
    IMPLAUSIBLE = "implausible"
    NO_BOUNDARY = "no_boundary"
    LAST_OF_SIDE = "last_of_side"


def _discarded(
    span: _TrackSpan, reason: SpanDiscardReason, observed_ms: int | None = None
) -> None:
    journal.write(
        entries.DurationDiscarded(
            position=span.position, reason=reason, observed_ms=observed_ms
        )
    )
