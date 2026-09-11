"""Local playhead: follow the tracklist between identifications.

After one identification seeds the current track and play offset, the
playhead advances locally: a gap resume steps to the next track, the side's end
becomes a run-out expectation, and a flip follows. When what is playing stops
fitting the model (a resume that doesn't fit the timing, or a fresh needle
drop), it flags a re-identify for a fresh call.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from enum import Enum, auto

from .. import journal
from ..collection.collection import Match, Matches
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


def reachable_from(match: Match, playing: NowPlaying) -> bool:
    """Whether the needle could have got from ``playing`` to ``match``.

    The track it is on or the one after it, on the record it is already
    reading. Anywhere else is a different record or a needle that jumped.
    """
    return (
        match.release.discogs_id == playing.release.discogs_id
        and 0 <= match.track.index - playing.track.index <= 1
    )


class ResumeVerdict(Enum):
    """What a resume after a gap turned out to be."""

    SAME_TRACK = auto()  # quiet passage within the current track
    ADVANCED = auto()  # stepped to the next track locally
    VERIFY = auto()  # probably the same track; confirm by identifying
    # Past the expected end of a seeded duration: probably the next track, but
    # the duration may belong to a different edit, so an identification decides.
    VERIFY_BOUNDARY = auto()
    REIDENTIFY = auto()  # no/diverged context; an identification is required


@dataclass(frozen=True)
class QuietWindow:
    """The stretch of quiet that music has just come back from, from where the
    quiet began to where the music did.

    A fingerprint's play offset can place a track's start inside it, before
    any music was audible, and the span and the end-of-side signal run long by
    the difference. What is measured here is that difference, and the anchor is
    left where the fingerprint put it: the window's own end is a level crossing
    and a debounce, which lag a soft attack by as much as the error being
    measured. A record whose starts land inside the quiet every time is
    matching a different edit, and that is a conclusion about the record rather
    than about one seed.
    """

    since: float
    until: float

    def before_music(self, started_at: float) -> float | None:
        """How long before the music a start inside this quiet falls, or None
        for one that falls on music.

        A start before the quiet is not inside it: a track that was already
        playing when the quiet began makes the quiet a passage within it.
        """
        if self.since <= started_at < self.until:
            return self.until - started_at
        return None


class Playhead(ABC):
    """Where the needle is, as everything above the tracklist asks it.

    One interface over two implementations: one release's tracklist, and
    several of them held together until what plays next settles which was
    right. A caller depends on this and never on which of them it was handed,
    so nothing above carries a branch for a record the collection could not
    tell apart.
    """

    @property
    @abstractmethod
    def now_playing(self) -> NowPlaying | None:
        """The track being played, as the likeliest reading has it."""
        ...

    @property
    @abstractmethod
    def settled(self) -> bool:
        """Whether one reading is left, so what it says can be relied on.

        False while several readings survive: the snapshot is still the
        likeliest of them, but nothing may be written down against it.
        """
        ...

    @abstractmethod
    def seed(
        self,
        matches: Matches,
        ident: Identification,
        *,
        now: float,
        quiet: QuietWindow | None = None,
    ) -> None:
        """Take an identification as the anchor, from what it could be.

        ``matches`` is likeliest first. An implementation that follows one
        release takes the first and drops the rest. ``quiet`` is the stretch
        the music just resumed from, where there is one, which the anchor is
        measured against rather than moved by.
        """
        ...

    @abstractmethod
    def playhead_ms(self, *, now: float) -> int:
        """How far into the current track the needle is."""
        ...

    @abstractmethod
    def near_track_end(self, *, now: float) -> bool:
        """Whether the needle is near enough the track's end to arm the
        looser gap rule."""
        ...

    @abstractmethod
    def at_end_of_side(self, *, now: float) -> bool:
        """Whether the side's last track has played out."""
        ...

    @abstractmethod
    def at_end_of_record(self, *, now: float) -> bool:
        """Whether the side that has played out is the record's last."""
        ...

    @abstractmethod
    def context(self) -> TrackRef | None:
        """Which track the needle is on."""
        ...

    @abstractmethod
    def next_context(self) -> TrackRef | None:
        """Which track follows it."""
        ...

    @abstractmethod
    def duration_known(self) -> bool:
        """Whether the current track has a duration to time against."""
        ...

    @abstractmethod
    def advance_on_resume(self, *, now: float) -> ResumeVerdict:
        """What music returning after a gap means for the playhead."""
        ...

    @abstractmethod
    def mark_verified(self, ref: TrackRef | None) -> None:
        """Record that a fingerprint confirmed the needle is on ``ref``."""
        ...

    @abstractmethod
    def verified_here(self) -> bool:
        """Whether a fingerprint confirmed the track the needle is on now."""
        ...

    @abstractmethod
    def reset(self) -> None:
        """Forget where the needle was; nothing is playing."""
        ...

    @abstractmethod
    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """What the sinks are told is playing, advanced to ``now``."""
        ...


class ReleasePlayhead(Playhead):
    """The needle's position in one release's tracklist."""

    def __init__(self):
        self._now_playing: NowPlaying | None = None
        # The track a fingerprint last confirmed the playhead was already on.
        # Further ambiguous resumes on that track are same-track without
        # asking again.
        self._verified_same: TrackRef | None = None

    @property
    def now_playing(self) -> NowPlaying | None:
        return self._now_playing

    @property
    def settled(self) -> bool:
        """One release's tracklist is one reading, so always."""
        return True

    def mark_verified(self, ref: TrackRef | None) -> None:
        self._verified_same = ref

    def verified_here(self) -> bool:
        return self._verified_same is not None and self._verified_same == self.context()

    # -- seeding from an identification ---------------------------------------

    def seed(
        self,
        matches: Matches,
        ident: Identification,
        *,
        now: float,
        quiet: QuietWindow | None = None,
    ) -> None:
        """Establish the current track from a match, seeding the playhead."""
        match = matches[0]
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
        # The start of the track is "now minus how far in the identification
        # found us". An offset measured against another edit lands before the
        # music, which is recorded rather than corrected: every reference the
        # signal offers is a threshold crossing, and a soft attack crosses one
        # later than it begins.
        started_at = now - offset / 1000.0
        before_music = None if quiet is None else quiet.before_music(started_at)
        self._now_playing = NowPlaying(
            release=match.release,
            track=track,
            started_at=started_at,
            match_similarity=match.similarity,
            fingerprint_id=ident.fingerprint_id,
            duration_seeded=duration_seeded,
        )
        journal.write(
            entries.PlayheadSeeded(
                release_id=match.release.discogs_id,
                position=track.position,
                title=track.title,
                started_t=journal.elapsed(started_at),
                duration_ms=track.duration_ms,
                duration_source=_duration_source(track.duration_ms, duration_seeded),
                before_music_ms=(
                    None if before_music is None else round(before_music * 1000)
                ),
            )
        )

    # -- queries --------------------------------------------------------------

    def playhead_ms(self, *, now: float) -> int:
        if self._now_playing is None:
            return 0
        return max(0, int((now - self._now_playing.started_at) * 1000))

    def near_track_end(self, *, now: float) -> bool:
        """True once the playhead is close to the track's expected end."""
        if self._now_playing is None:
            return False
        duration = self._now_playing.track.duration_ms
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
        if self._now_playing is None:
            return False
        track = self._now_playing.track
        after = self._now_playing.release.track_after(track)
        if after is not None and after.side == track.side:
            return False
        if track.duration_ms is None:
            return True
        return self.near_track_end(now=now)

    def at_end_of_record(self, *, now: float) -> bool:
        """True where the side playing out is the last one on the record.

        A side letter orders the sides, so the last is the highest of them.
        A tracklist with no side letters at all (a CD-style one, which the
        vinyl filter mostly keeps out) is one side, and its end is the
        record's end.
        """
        if self._now_playing is None or not self.at_end_of_side(now=now):
            return False
        release = self._now_playing.release
        sides = {track.side for track in release.tracks}
        return self._now_playing.track.side == max(sides)

    def context(self) -> TrackRef | None:
        """Where the playhead has the needle, if anywhere."""
        if self._now_playing is None:
            return None
        return self._now_playing.release.ref(self._now_playing.track)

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
        return self._now_playing is not None and (
            self._now_playing.track.duration_ms is not None
        )

    # -- advancing ------------------------------------------------------------

    def advance_on_resume(self, *, now: float) -> ResumeVerdict:
        """Judge a resume after a gap; advance when confident."""
        if self._now_playing is None:
            return ResumeVerdict.REIDENTIFY
        track = self._now_playing.track
        if track.duration_ms is None:
            # No timing model to judge against: let an identification arbitrate.
            return ResumeVerdict.VERIFY
        elapsed_ms = (now - self._now_playing.started_at) * 1000.0
        if elapsed_ms < track.duration_ms * _RESUME_MIN_PLAYED_FRACTION:
            # Well before the track's expected end: a quiet bridge.
            return ResumeVerdict.SAME_TRACK
        if elapsed_ms < track.duration_ms * _RESUME_CONFIDENT_FRACTION:
            return ResumeVerdict.VERIFY
        if self._now_playing.duration_seeded:
            return ResumeVerdict.VERIFY_BOUNDARY
        nxt = self._now_playing.release.track_after(self._now_playing.track)
        if nxt is None:
            # Past the last track: the playhead has left the side; re-identify.
            return ResumeVerdict.REIDENTIFY
        # A local advance is not an identification: the previous track's
        # fingerprint_id/match_similarity would be stale in the payload. Null until
        # an identification confirms this track.
        self._now_playing = replace(
            self._now_playing,
            track=nxt,
            started_at=now,
            fingerprint_id=None,
            match_similarity=None,
            duration_seeded=False,
        )
        return ResumeVerdict.ADVANCED

    def reset(self) -> None:
        self._now_playing = None
        self._verified_same = None

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """A snapshot with the playhead advanced to ``now``."""
        if self._now_playing is None:
            return None
        # Past the track's published end included. The offset is what a sink
        # derives the track's start from, and a start derived from an offset
        # held at the duration is late by however far the playhead overran:
        # a short intro identified after it ended was written down as
        # starting nine seconds after it did. Whatever draws a bar clamps.
        return self._now_playing.snapshot(play_offset_ms=self.playhead_ms(now=now))
