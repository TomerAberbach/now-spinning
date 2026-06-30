"""Local playhead: follow the tracklist between identifications.

After one ACR identification seeds the current track and play offset, the
tracker advances locally: inter-track resumes step to the next track, the end
of a side becomes a run-out expectation, and a flip follows. When reality
diverges from the model (a resume that doesn't fit the timing, or a fresh
needle drop), it flags a re-identify so the orchestrator calls ACR again.
"""

from __future__ import annotations

import time

from ..catalog.discogs import Match
from ..models import Identification, NowPlaying, Release, Track

# A resume before this fraction of the current track's expected duration has
# played is treated as an intra-track quiet passage, not a track boundary.
_RESUME_MIN_PLAYED_FRACTION = 0.5


class Tracker:
    def __init__(self):
        self.now_playing: NowPlaying | None = None
        self._track_started_at: float | None = None  # monotonic, for the playhead

    # -- seeding from an identification ---------------------------------------

    def seed(
        self, match: Match, ident: Identification, *, now: float | None = None
    ) -> NowPlaying:
        """Establish the current track from an ACR match, seeding the playhead."""
        now = time.monotonic() if now is None else now
        offset = ident.play_offset_ms or 0
        self.now_playing = NowPlaying(
            release=match.release,
            track=match.track,
            play_offset_ms=offset,
            match_score=match.score,
            acrid=ident.acrid,
            external=dict(ident.external),
        )
        # Treat the start of the track as "now minus where ACR found us".
        self._track_started_at = now - offset / 1000.0
        return self.now_playing

    # -- queries --------------------------------------------------------------

    def playhead_ms(self, *, now: float | None = None) -> int:
        if self.now_playing is None or self._track_started_at is None:
            return 0
        now = time.monotonic() if now is None else now
        return max(0, int((now - self._track_started_at) * 1000))

    def _track_after(self, release: Release, track: Track) -> Track | None:
        # ``index`` is 1-based and sequential across the tracklist (build_tracks).
        return next((t for t in release.tracks if t.index == track.index + 1), None)

    def at_end_of_side(self) -> bool:
        """True when the current track is the last on its side."""
        if self.now_playing is None:
            return False
        release = self.now_playing.release
        side_tracks = release.tracks_on_side(self.now_playing.track.side)
        if not side_tracks:
            return False
        return self.now_playing.track.index == side_tracks[-1].index

    # -- advancing ------------------------------------------------------------

    def advance_on_resume(self, *, now: float | None = None) -> bool:
        """Move to the next track after an inter-track gap.

        Returns ``True`` if the playhead advanced locally, or ``False`` to
        tell the orchestrator to re-identify (end of side, or no current
        context).
        """
        if self.now_playing is None:
            return False
        now = time.monotonic() if now is None else now
        track = self.now_playing.track
        if track.duration_ms is not None and self._track_started_at is not None:
            # A resume well before the track's expected end is a long intra-track
            # gap (a quiet bridge), not a track boundary: keep the same track.
            elapsed_ms = (now - self._track_started_at) * 1000.0
            if elapsed_ms < track.duration_ms * _RESUME_MIN_PLAYED_FRACTION:
                return True
        nxt = self._track_after(self.now_playing.release, self.now_playing.track)
        if nxt is None:
            # Past the last track: reality has diverged; re-identify.
            return False
        self.now_playing.track = nxt
        self.now_playing.play_offset_ms = 0
        self._track_started_at = now
        return True

    def reset(self) -> None:
        self.now_playing = None
        self._track_started_at = None

    def current_snapshot(self, *, now: float | None = None) -> dict | None:
        """A JSON-ready snapshot with the playhead refreshed to ``now``."""
        if self.now_playing is None:
            return None
        offset = self.playhead_ms(now=now)
        duration = self.now_playing.track.duration_ms
        if duration is not None:
            # The local playhead keeps advancing after playback halts (run-out /
            # stopped); never report past the track's end.
            offset = min(offset, duration)
        self.now_playing.play_offset_ms = offset
        return self.now_playing.snapshot()
