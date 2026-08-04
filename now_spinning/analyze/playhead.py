"""Local playhead: follow the tracklist between identifications.

After one identification seeds the current track and play offset, the
playhead advances locally: a gap resume steps to the next track, the side's end
becomes a run-out expectation, and a flip follows. When what is playing stops
fitting the model (a resume that doesn't fit the timing, or a fresh needle
drop), it flags a re-identify for a fresh call.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, auto

from .. import journal
from ..collection.collection import Match
from ..collection.release import Release, Track, TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot, UpNext


@dataclass(frozen=True)
class NowPlaying:
    """The currently-resolved music context, tracked locally between IDs.

    The playhead is the single ``started_at`` anchor; offsets derive from it
    at read time, never stored (two copies could drift).

    Frozen, and replaced rather than edited, because a caller holding one
    across an advance is holding what was playing before it — which is what
    the advance is judged against. Edited in place, that reading turns into
    the next track's the moment the playhead steps.
    """

    release: Release
    track: Track
    started_at: float  # *monotonic* moment the track began, not wall-clock
    match_similarity: float | None = None
    fingerprint_id: str | None = None
    # The track duration comes from the identification rather than Discogs. It
    # may have matched a different edit, so it arms the timing model but never
    # advances tracks locally.
    duration_seeded: bool = False

    def snapshot(self, *, play_offset_ms: int) -> NowPlayingSnapshot:
        """A frozen view of this context at one playhead moment."""
        nxt = self.release.track_after(self.track)
        return NowPlayingSnapshot(
            artist=self.release.artist,
            release_title=self.release.title,
            discogs_release_id=self.release.discogs_id,
            side=self.track.side,
            track_position=self.track.position,
            track_index=self.track.index,
            track_title=self.track.title,
            play_offset_ms=play_offset_ms,
            duration_ms=self.track.duration_ms,
            fingerprint_id=self.fingerprint_id,
            match_similarity=self.match_similarity,
            cover_image=self.release.cover_image,
            next_track=(
                UpNext(
                    side=nxt.side,
                    track_position=nxt.position,
                    track_index=nxt.index,
                    track_title=nxt.title,
                    duration_ms=nxt.duration_ms,
                )
                if nxt is not None
                else None
            ),
        )


# Treat a resume before this fraction of the current track's expected duration
# has played as an intra-track quiet passage, not a track boundary.
_RESUME_MIN_PLAYED_FRACTION = 0.5
# Only a resume past this fraction advances locally with confidence. Between
# the two fractions the situation is ambiguous, since a quiet tail can read as
# a gap-plus-resume well before the track's nominal end, so an identification
# arbitrates.
_RESUME_CONFIDENT_FRACTION = 0.95
# Past this fraction the track should end soon: the state machine arms its
# looser near-end gap detection (short/noisy gaps the strict rules miss).
_NEAR_END_FRACTION = 0.8


def _duration_source(duration_ms: int | None, seeded: bool) -> str:
    """Where the duration arming the timing model came from.

    A duration seeded from an identification may belong to a different edit,
    so it arms the model but never advances the playhead on its own; a
    tracklist duration does both. Cached observed durations reach the
    tracklist before the playhead sees it and are trusted the same way, so they
    read as ``tracklist`` here.
    """
    if duration_ms is None:
        return "none"
    return "fingerprint" if seeded else "tracklist"


class ResumeVerdict(Enum):
    """What a resume after a gap turned out to be."""

    SAME_TRACK = auto()  # quiet passage within the current track
    ADVANCED = auto()  # stepped to the next track locally
    VERIFY = auto()  # probably the same track; confirm by identifying
    # Past the expected end of a seeded duration: probably the next track, but
    # the duration may belong to a different edit, so an identification decides.
    VERIFY_BOUNDARY = auto()
    REIDENTIFY = auto()  # no/diverged context; an identification is required


class Playhead:
    def __init__(self):
        self.now_playing: NowPlaying | None = None
        # The track a fingerprint last confirmed the playhead was already on.
        # Further ambiguous resumes on that track are same-track without
        # asking again.
        self.verified_same: TrackRef | None = None

    # -- seeding from an identification ---------------------------------------

    def seed(self, match: Match, ident: Identification, *, now: float) -> NowPlaying:
        """Establish the current track from a match, seeding the playhead."""
        offset = ident.play_offset_ms or 0
        track = match.track
        duration_seeded = False
        if track.duration_ms is None and ident.duration_ms:
            # Discogs left the duration blank but the identification knows
            # the recording's;
            # without one the whole timing model (verify bands, near-end gap
            # rule, overrun check) is disarmed. Scoped to this NowPlaying; the
            # release's own tracklist stays as Discogs published it.
            track = replace(track, duration_ms=ident.duration_ms)
            duration_seeded = True
        self.now_playing = NowPlaying(
            release=match.release,
            track=track,
            # Treat the start of the track as "now minus how far in the
            # identification found us".
            started_at=now - offset / 1000.0,
            match_similarity=match.similarity,
            fingerprint_id=ident.fingerprint_id,
            duration_seeded=duration_seeded,
        )
        journal.write(
            entries.PlayheadSeeded(
                release_id=match.release.discogs_id,
                position=track.position,
                title=track.title,
                started_at=round(self.now_playing.started_at, 3),
                duration_ms=track.duration_ms,
                duration_source=_duration_source(track.duration_ms, duration_seeded),
            )
        )
        return self.now_playing

    # -- queries --------------------------------------------------------------

    def playhead_ms(self, *, now: float) -> int:
        if self.now_playing is None:
            return 0
        return max(0, int((now - self.now_playing.started_at) * 1000))

    def near_track_end(self, *, now: float) -> bool:
        """True once the playhead is close to the track's expected end."""
        if self.now_playing is None:
            return False
        duration = self.now_playing.track.duration_ms
        if duration is None:
            return False
        return self.playhead_ms(now=now) >= duration * _NEAR_END_FRACTION

    def at_end_of_side(self, *, now: float) -> bool:
        """True in the tail of the side's last track, where run-out is plausible.

        The track scope alone is too coarse: the last track can have quiet
        passages of its own, and arming run-out detection from its first second
        misreads them as the run-out groove. So the playhead must also sit near
        the track's end, unless the duration is unknown, when the whole track
        counts.
        """
        if self.now_playing is None:
            return False
        release = self.now_playing.release
        side_tracks = release.tracks_on_side(self.now_playing.track.side)
        if not side_tracks or self.now_playing.track.index != side_tracks[-1].index:
            return False
        if self.now_playing.track.duration_ms is None:
            return True
        return self.near_track_end(now=now)

    def context(self) -> TrackRef | None:
        """Where the playhead has the needle, if anywhere."""
        if self.now_playing is None:
            return None
        return self.now_playing.release.ref(self.now_playing.track)

    def next_context(self) -> TrackRef | None:
        """Where the needle would be one track on: what an ambiguous
        fingerprint taken near a boundary is as likely to have caught."""
        context = self.context()
        return None if context is None else context.successor()

    def duration_known(self) -> bool:
        """Whether the current track has a duration to time anything against.

        Without one the verify bands, the near-end gap rule and the overrun
        check are all disarmed, which is a question about the playhead rather
        than about a track someone went and fetched.
        """
        return self.now_playing is not None and (
            self.now_playing.track.duration_ms is not None
        )

    # -- advancing ------------------------------------------------------------

    def advance_on_resume(self, *, now: float) -> ResumeVerdict:
        """Judge a resume after a gap; advance when confident."""
        if self.now_playing is None:
            return ResumeVerdict.REIDENTIFY
        track = self.now_playing.track
        if track.duration_ms is None:
            # No timing model to judge against: let an identification arbitrate.
            return ResumeVerdict.VERIFY
        elapsed_ms = (now - self.now_playing.started_at) * 1000.0
        if elapsed_ms < track.duration_ms * _RESUME_MIN_PLAYED_FRACTION:
            # Well before the track's expected end: a quiet bridge.
            return ResumeVerdict.SAME_TRACK
        if elapsed_ms < track.duration_ms * _RESUME_CONFIDENT_FRACTION:
            return ResumeVerdict.VERIFY
        if self.now_playing.duration_seeded:
            return ResumeVerdict.VERIFY_BOUNDARY
        nxt = self.now_playing.release.track_after(self.now_playing.track)
        if nxt is None:
            # Past the last track: the playhead has left the side; re-identify.
            return ResumeVerdict.REIDENTIFY
        # A local advance is not an identification: the previous track's
        # fingerprint_id/match_similarity would be stale in the payload. Null until
        # an identification confirms this track.
        self.now_playing = replace(
            self.now_playing,
            track=nxt,
            started_at=now,
            fingerprint_id=None,
            match_similarity=None,
            duration_seeded=False,
        )
        return ResumeVerdict.ADVANCED

    def reset(self) -> None:
        self.now_playing = None
        self.verified_same = None

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """A snapshot with the playhead advanced to ``now``."""
        if self.now_playing is None:
            return None
        offset = self.playhead_ms(now=now)
        duration = self.now_playing.track.duration_ms
        if duration is not None:
            # The local playhead keeps advancing after playback halts (run-out,
            # stopped); never report past the track's end.
            offset = min(offset, duration)
        return self.now_playing.snapshot(play_offset_ms=offset)
