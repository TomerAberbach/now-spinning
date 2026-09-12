from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, auto

from .. import journal
from ..collection.collection import Reading, Readings
from ..collection.release import Release, Track, TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot, ReleaseInfo, TrackInfo


@dataclass(frozen=True)
class NowPlaying:
    release: Release
    track: Track
    started_at: float  # on the monotonic time base, never the wall clock
    match_similarity: float | None = None
    fingerprint_id: str | None = None
    seeded_duration_ms: int | None = None

    @property
    def duration_ms(self) -> int | None:
        return _duration_in_force(self.track, self.seeded_duration_ms)

    def snapshot(self, *, play_offset_ms: int) -> NowPlayingSnapshot:
        nxt = self.release.track_after(self.track)
        return NowPlayingSnapshot(
            release=ReleaseInfo(
                discogs_id=self.release.discogs_id,
                artist=self.release.artist,
                title=self.release.title,
                cover_image=self.release.cover_image,
            ),
            track=_track_info(self.track, self.duration_ms),
            play_offset_ms=play_offset_ms,
            fingerprint_id=self.fingerprint_id,
            match_similarity=self.match_similarity,
            next_track=None if nxt is None else _track_info(nxt, nxt.duration_ms),
        )


def _duration_in_force(track: Track, seeded_ms: int | None) -> int | None:
    if track.duration_ms is not None:
        return track.duration_ms
    return seeded_ms


def _track_info(track: Track, duration_ms: int | None) -> TrackInfo:
    return TrackInfo(
        side=track.side,
        position=track.position,
        index=track.index,
        title=track.title,
        duration_ms=duration_ms,
    )


# Fractions of the expected duration. A resume before the first is a quiet
# passage inside the track. One past the second is the next track. Between
# them a quiet tail reads as a gap well before the track's end, so an
# identification arbitrates. Past the third the looser near-end gap rule is
# armed.
_RESUME_MIN_PLAYED_FRACTION = 0.5
_RESUME_CONFIDENT_FRACTION = 0.95
_NEAR_END_FRACTION = 0.8
# Two releases sharing several titles never narrow, and each boundary left in
# the side would cost an identify call.
_MAX_UNSETTLED_BOUNDARIES = 3


def reachable_from(match: Reading, playing: NowPlaying) -> bool:
    return _reaches(match, playing.release, playing.track)


def _reaches(match: Reading, release: Release, track: Track) -> bool:
    return (
        match.release.discogs_id == release.discogs_id
        and 0 <= match.track.index - track.index <= 1
    )


class GapVerdict(Enum):
    SPURIOUS = auto()
    REAL = auto()
    UNDECIDED = auto()


@dataclass(frozen=True)
class ResumeVerdict:
    gap: GapVerdict
    advanced: bool = False
    ask: str | None = None


@dataclass(frozen=True)
class SilenceWindow:
    since: float
    until: float

    def before_music(self, started_at: float) -> float | None:
        if self.since <= started_at < self.until:
            return self.until - started_at
        return None


@dataclass(frozen=True)
class _Reading:
    release: Release
    track: Track
    match_similarity: float | None
    seeded_duration_ms: int | None

    @classmethod
    def of(cls, match: Reading, ident: Identification) -> _Reading:
        track = match.track
        return cls(
            release=match.release,
            track=track,
            match_similarity=match.similarity,
            seeded_duration_ms=(
                ident.duration_ms or None if track.duration_ms is None else None
            ),
        )

    @property
    def ref(self) -> TrackRef:
        return self.release.ref(self.track)

    @property
    def duration_ms(self) -> int | None:
        return _duration_in_force(self.track, self.seeded_duration_ms)

    @property
    def duration_source(self) -> str:
        if self.track.duration_ms is not None:
            return "tracklist"
        return "none" if self.seeded_duration_ms is None else "fingerprint"

    def reached_by(self, match: Reading) -> bool:
        return _reaches(match, self.release, self.track)

    def near_track_end(self, elapsed_ms: int) -> bool:
        duration = self.duration_ms
        return duration is not None and elapsed_ms >= duration * _NEAR_END_FRACTION

    def at_end_of_side(self, elapsed_ms: int) -> bool:
        after = self.release.track_after(self.track)
        if after is not None and after.side == self.track.side:
            return False
        if self.duration_ms is None:
            return True
        return self.near_track_end(elapsed_ms)

    def at_end_of_record(self, elapsed_ms: int) -> bool:
        if not self.at_end_of_side(elapsed_ms):
            return False
        sides = {track.side for track in self.release.tracks}
        return self.track.side == max(sides)


@dataclass(frozen=True)
class _Anchored:
    started_at: float
    fingerprint_id: str | None
    likeliest: _Reading
    alternatives: tuple[_Reading, ...] = ()

    @property
    def readings(self) -> tuple[_Reading, ...]:
        return (self.likeliest, *self.alternatives)

    def elapsed_ms(self, now: float) -> int:
        return max(0, int((now - self.started_at) * 1000))

    def now_playing(self) -> NowPlaying:
        return NowPlaying(
            release=self.likeliest.release,
            track=self.likeliest.track,
            started_at=self.started_at,
            match_similarity=self.likeliest.match_similarity,
            fingerprint_id=self.fingerprint_id,
            seeded_duration_ms=self.likeliest.seeded_duration_ms,
        )


@dataclass(frozen=True)
class Seeded:
    previous: TrackRef | None
    changed: bool
    duration_learned: bool


class Playhead:
    def __init__(self) -> None:
        self._anchored: _Anchored | None = None
        self._verified_same: TrackRef | None = None
        self._boundaries = 0

    @property
    def now_playing(self) -> NowPlaying | None:
        return None if self._anchored is None else self._anchored.now_playing()

    @property
    def settled(self) -> bool:
        return self._anchored is None or not self._anchored.alternatives

    def playhead_ms(self, *, now: float) -> int:
        return 0 if self._anchored is None else self._anchored.elapsed_ms(now)

    def context(self) -> TrackRef | None:
        return None if self._anchored is None else self._anchored.likeliest.ref

    def next_track_ref(self) -> TrackRef | None:
        context = self.context()
        return None if context is None else context.successor()

    def _duration_known(self) -> bool:
        return (
            self._anchored is not None
            and self._anchored.likeliest.duration_ms is not None
        )

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """The offset runs past the published duration, unclamped.

        A sink derives the track's start from it, and a clamped offset dates
        the start late by however far the playhead overran.
        """
        playing = self.now_playing
        if playing is None:
            return None
        return playing.snapshot(play_offset_ms=self.playhead_ms(now=now))

    def mark_verified(self, ref: TrackRef | None) -> None:
        self._verified_same = ref

    def _verified_here(self) -> bool:
        return self._verified_same is not None and self._verified_same == self.context()

    def reset(self) -> None:
        self._anchored = None
        self._verified_same = None
        self._boundaries = 0

    def at_end_of_side(self, *, now: float) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return all(reading.at_end_of_side(elapsed) for reading in anchored.readings)

    def at_end_of_record(self, *, now: float) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return all(reading.at_end_of_record(elapsed) for reading in anchored.readings)

    def near_track_end(self, *, now: float) -> bool:
        # Any reading, unlike the two above: this arms a gap rule whose
        # catch a resume still has to prove, and a missed boundary is what
        # keeps the readings from narrowing.
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return any(reading.near_track_end(elapsed) for reading in anchored.readings)

    def seed(
        self,
        readings: Readings,
        ident: Identification,
        *,
        now: float,
        quiet: SilenceWindow | None = None,
    ) -> Seeded:
        """``quiet`` is measured against the anchor and never moves it.

        A start the fingerprint places inside the quiet is the offset of
        another edit, and the window's own end lags a soft attack by as much
        as the error being measured.
        """
        previous = self.context()
        duration_was_known = self._duration_known()
        narrowed = Readings.of(
            tuple(match for match in readings.all if self._reaches(match))
        )
        kept = readings if narrowed is None else narrowed
        self._anchored = _Anchored(
            started_at=now - (ident.play_offset_ms or 0) / 1000.0,
            fingerprint_id=ident.fingerprint_id,
            likeliest=_Reading.of(kept.likeliest, ident),
            alternatives=tuple(
                _Reading.of(match, ident) for match in kept.alternatives
            ),
        )
        self._boundaries = 0
        self._verified_same = None
        self._journal_seed(self._anchored, quiet)
        return Seeded(
            previous=previous,
            changed=self.context() != previous,
            duration_learned=not duration_was_known and self._duration_known(),
        )

    def _reaches(self, match: Reading) -> bool:
        anchored = self._anchored
        return anchored is not None and any(
            reading.reached_by(match) for reading in anchored.readings
        )

    def _journal_seed(self, anchored: _Anchored, quiet: SilenceWindow | None) -> None:
        leading = anchored.likeliest
        before_music = (
            None if quiet is None else quiet.before_music(anchored.started_at)
        )
        journal.write(
            entries.PlayheadSeeded(
                release_id=leading.release.discogs_id,
                position=leading.track.position,
                title=leading.track.title,
                started_t=journal.elapsed(anchored.started_at),
                duration_ms=leading.duration_ms,
                duration_source=leading.duration_source,
                before_music_ms=(
                    None if before_music is None else round(before_music * 1000)
                ),
            )
        )
        if not self.settled:
            journal.write(
                entries.PlayheadUnsettled(readings=len(anchored.readings), boundaries=0)
            )

    def resume(self, *, now: float) -> ResumeVerdict:
        anchored = self._anchored
        if anchored is None:
            return ResumeVerdict(GapVerdict.UNDECIDED, ask="arbitrate")
        if anchored.alternatives:
            asking = self._ask_to_narrow(anchored)
            if asking is not None:
                return asking
            anchored = self._stop_narrowing(anchored)
        return self._advance(anchored, now=now)

    def _ask_to_narrow(self, anchored: _Anchored) -> ResumeVerdict | None:
        self._boundaries += 1
        if self._boundaries > _MAX_UNSETTLED_BOUNDARIES:
            return None
        journal.write(
            entries.PlayheadUnsettled(
                readings=len(anchored.readings), boundaries=self._boundaries
            )
        )
        return ResumeVerdict(GapVerdict.REAL, ask="reidentify")

    def _stop_narrowing(self, anchored: _Anchored) -> _Anchored:
        settled = replace(anchored, alternatives=())
        self._anchored = settled
        journal.write(entries.PlayheadSettled())
        return settled

    def _advance(self, anchored: _Anchored, *, now: float) -> ResumeVerdict:
        reading = anchored.likeliest
        duration_ms = reading.duration_ms
        if duration_ms is None:
            return ResumeVerdict(GapVerdict.SPURIOUS, ask="verify")
        elapsed_ms = anchored.elapsed_ms(now)
        if elapsed_ms < duration_ms * _RESUME_MIN_PLAYED_FRACTION:
            return ResumeVerdict(GapVerdict.SPURIOUS)
        if elapsed_ms < duration_ms * _RESUME_CONFIDENT_FRACTION:
            return ResumeVerdict(
                GapVerdict.SPURIOUS, ask=None if self._verified_here() else "verify"
            )
        if reading.track.duration_ms is None:
            # A seeded duration may be another edit's, so it never advances
            # the playhead on its own.
            return ResumeVerdict(GapVerdict.UNDECIDED, ask="arbitrate")
        nxt = reading.release.track_after(reading.track)
        if nxt is None:
            return ResumeVerdict(GapVerdict.REAL, ask="reidentify")
        # A local advance is no identification, so nothing of the track
        # before is carried onto this one.
        self._anchored = _Anchored(
            started_at=now,
            fingerprint_id=None,
            likeliest=replace(
                reading, track=nxt, match_similarity=None, seeded_duration_ms=None
            ),
        )
        return ResumeVerdict(
            GapVerdict.REAL,
            advanced=True,
            ask=None if nxt.duration_ms is not None else "advanced_without_duration",
        )
