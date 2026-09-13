from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, StrEnum, auto

from .. import journal
from ..collection.collection import Reading, Readings
from ..collection.release import Release, Track, TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot, ReleaseInfo, TrackInfo


@dataclass(frozen=True)
class PublishedDuration:
    """A length the tracklist lists, or one observed on this pressing and
    overlaid on it. Where it places the track's end is proven."""

    ms: int
    proven = True


@dataclass(frozen=True)
class SeededDuration:
    """The identified recording's length, adopted where the tracklist lists
    none. It arms the timing model, but the identifier may have matched
    another edit, so a moment it places inside the track may be the
    boundary. It proves nothing a resume would otherwise ask about."""

    ms: int
    proven = False


@dataclass(frozen=True)
class LearnedDuration:
    """A length a pressing filed elsewhere lent the tracklist, which may be
    another edit's, so it is trusted as a seeded one is: it arms the timing
    model and proves nothing."""

    ms: int
    proven = False


TrackDuration = PublishedDuration | SeededDuration | LearnedDuration


@dataclass(frozen=True)
class NowPlaying:
    """``fingerprint_id`` is the fingerprint that anchored ``started_at`` at
    the track's own start, and None where a local advance placed it or where
    the recording identified was a medley the track is a later part of, or
    a later part of a medley the track is."""

    release: Release
    track: Track
    started_at: float  # on the monotonic time base, never the wall clock
    match_similarity: float | None = None
    fingerprint_id: str | None = None
    seeded_duration_ms: int | None = None

    @property
    def duration(self) -> TrackDuration | None:
        return _duration_of(self.track, self.seeded_duration_ms)

    @property
    def duration_ms(self) -> int | None:
        duration = self.duration
        return None if duration is None else duration.ms

    def snapshot(
        self, *, play_offset_ms: int, settled: bool = True
    ) -> NowPlayingSnapshot:
        next_track = self.release.track_after(self.track)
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
            next_track=None
            if next_track is None
            else _track_info(next_track, next_track.duration_ms),
            settled=settled,
        )


def _duration_of(track: Track, seeded_ms: int | None) -> TrackDuration | None:
    """The identifier's length displaces a learned one: it measured the
    recording that fingerprinted on the platter, and a learned length is
    another pressing's. Neither displaces a published one."""
    if seeded_ms is not None:
        return SeededDuration(seeded_ms)
    if track.duration_ms is None:
        return None
    if track.duration_learned:
        return LearnedDuration(track.duration_ms)
    return PublishedDuration(track.duration_ms)


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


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


def reachable_from(reading: Reading, now_playing: NowPlaying) -> bool:
    return _reaches(reading, now_playing.release, now_playing.track)


def _reaches(reading: Reading, release: Release, track: Track) -> bool:
    return (
        reading.release.discogs_id == release.discogs_id
        and 0 <= reading.track.index - track.index <= 1
    )


class PlayheadAsk(StrEnum):
    ARBITRATE = "arbitrate"
    REIDENTIFY = "reidentify"
    VERIFY = "verify"
    ADVANCED_WITHOUT_DURATION = "advanced_without_duration"


class DurationSource(StrEnum):
    TRACKLIST = "tracklist"
    FINGERPRINT = "fingerprint"
    LEARNED = "learned"
    NONE = "none"


class GapVerdict(Enum):
    SPURIOUS = auto()
    REAL = auto()
    UNDECIDED = auto()


@dataclass(frozen=True)
class ResumeVerdict:
    """``settled_readings`` records that this resume gave up telling the
    readings apart and took the likeliest."""

    gap: GapVerdict
    advanced: bool = False
    ask: PlayheadAsk | None = None
    settled_readings: bool = False


@dataclass(frozen=True)
class SilenceWindow:
    since: float
    until: float

    def before_music(self, started_at: float) -> float | None:
        if self.since <= started_at < self.until:
            return self.until - started_at
        return None

    def before_quiet(self, started_at: float) -> float | None:
        if started_at < self.since:
            return self.since - started_at
        return None


@dataclass(frozen=True)
class _Reading:
    """``medley_part`` records that the identification and the track are a
    medley and one of its parts, and which part. The medley's length is not
    the track's, and the identifier measures its play offset from the
    recording it named, so a part after the first is anchored some unknown
    length of earlier parts away from the track's own start."""

    release: Release
    track: Track
    match_similarity: float | None
    seeded_duration_ms: int | None
    medley_part: int | None = None

    @classmethod
    def of(cls, reading: Reading, identification: Identification) -> _Reading:
        track = reading.track
        adopt = (
            track.duration_ms is None or track.duration_learned
        ) and reading.medley_part is None
        return cls(
            release=reading.release,
            track=track,
            match_similarity=reading.similarity,
            seeded_duration_ms=identification.duration_ms or None if adopt else None,
            medley_part=reading.medley_part,
        )

    @property
    def track_ref(self) -> TrackRef:
        return self.release.ref(self.track)

    @property
    def duration(self) -> TrackDuration | None:
        return _duration_of(self.track, self.seeded_duration_ms)

    @property
    def duration_ms(self) -> int | None:
        duration = self.duration
        return None if duration is None else duration.ms

    @property
    def anchored_at_start(self) -> bool:
        """Whether the identifier's play offset was measured from the track's
        own start, which a medley part after the first is not."""
        return self.medley_part in (None, 0)

    @property
    def end_proven(self) -> bool:
        """Whether ``started_at`` plus the duration is where the track ends: a
        published length, from an anchor at the track's own start."""
        duration = self.duration
        return duration is not None and duration.proven and self.anchored_at_start

    @property
    def duration_source(self) -> DurationSource:
        match self.duration:
            case None:
                return DurationSource.NONE
            case PublishedDuration():
                return DurationSource.TRACKLIST
            case SeededDuration():
                return DurationSource.FINGERPRINT
            case LearnedDuration():
                return DurationSource.LEARNED

    def reached_by(self, reading: Reading) -> bool:
        return _reaches(reading, self.release, self.track)

    def near_track_end(self, elapsed_ms: int) -> bool:
        duration_ms = self.duration_ms
        return (
            duration_ms is not None and elapsed_ms >= duration_ms * _NEAR_END_FRACTION
        )

    def at_end_of_side(self, elapsed_ms: int) -> bool:
        next_track = self.release.track_after(self.track)
        if next_track is not None and next_track.side == self.track.side:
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
    """``verified`` records that the identifier has confirmed the likeliest
    reading since this anchor was set. Against a published duration that is
    the one verify a track gets. Against a seeded one it holds nothing, so
    every resume inside the band asks."""

    started_at: float
    fingerprint_id: str | None
    likeliest: _Reading
    alternatives: tuple[_Reading, ...] = ()
    verified: bool = False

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
    """``settled_learned`` records that the seed narrowed several readings
    to one, and ``duration_learned`` that the track's duration is one the
    sinks were not told: there was none, or the identifier's own length
    displaced a lent one."""

    previous_track_ref: TrackRef | None
    changed: bool
    duration_learned: bool
    settled_learned: bool


class Playhead:
    def __init__(self) -> None:
        self._anchored: _Anchored | None = None
        self._boundaries = 0

    @property
    def now_playing(self) -> NowPlaying | None:
        return None if self._anchored is None else self._anchored.now_playing()

    @property
    def settled(self) -> bool:
        return self._anchored is None or not self._anchored.alternatives

    def offset_ms(self, *, now: float) -> int:
        return 0 if self._anchored is None else self._anchored.elapsed_ms(now)

    def track_ref(self) -> TrackRef | None:
        return None if self._anchored is None else self._anchored.likeliest.track_ref

    def next_track_ref(self) -> TrackRef | None:
        track_ref = self.track_ref()
        return None if track_ref is None else track_ref.successor()

    def _known_duration_ms(self) -> int | None:
        return None if self._anchored is None else self._anchored.likeliest.duration_ms

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """The offset runs past the published duration, unclamped.

        A sink derives the track's start from it, and a clamped offset dates
        the start late by however far the playhead overran.
        """
        now_playing = self.now_playing
        if now_playing is None:
            return None
        return now_playing.snapshot(
            play_offset_ms=self.offset_ms(now=now), settled=self.settled
        )

    def mark_verified(self) -> None:
        """The identifier confirmed the anchored track. The next resume inside
        the verify band asks nothing, where the duration is proof of where the
        band lies."""
        if self._anchored is not None:
            self._anchored = replace(self._anchored, verified=True)

    def reset(self) -> None:
        self._anchored = None
        self._boundaries = 0

    def at_end_of_side(self, *, now: float) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed_ms = anchored.elapsed_ms(now)
        return all(reading.at_end_of_side(elapsed_ms) for reading in anchored.readings)

    def at_end_of_record(self, *, now: float) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed_ms = anchored.elapsed_ms(now)
        return all(
            reading.at_end_of_record(elapsed_ms) for reading in anchored.readings
        )

    def near_track_end(self, *, now: float) -> bool:
        # Any reading, unlike the two above: this arms a gap rule whose
        # catch a resume still has to prove, and a missed boundary is what
        # keeps the readings from narrowing.
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed_ms = anchored.elapsed_ms(now)
        return any(reading.near_track_end(elapsed_ms) for reading in anchored.readings)

    def seed(
        self,
        readings: Readings,
        identification: Identification,
        *,
        now: float,
        silence_window: SilenceWindow | None = None,
    ) -> Seeded:
        """``silence_window`` is measured against the anchor and never moves it.

        A start the fingerprint places inside the quiet is the offset of
        another edit, and the window's own end lags a soft attack by as much
        as the error being measured.
        """
        previous_track_ref = self.track_ref()
        previous_releases = self._release_ids()
        duration_before = self._known_duration_ms()
        was_settled = self.settled
        narrowed_readings = Readings.of(
            tuple(reading for reading in readings.all if self._reaches(reading))
        )
        kept_readings = readings if narrowed_readings is None else narrowed_readings
        likeliest = _Reading.of(kept_readings.likeliest, identification)
        self._anchored = _Anchored(
            started_at=now - (identification.play_offset_ms or 0) / 1000.0,
            fingerprint_id=identification.fingerprint_id
            if likeliest.anchored_at_start
            else None,
            likeliest=likeliest,
            alternatives=tuple(
                _Reading.of(reading, identification)
                for reading in kept_readings.alternatives
            ),
        )
        # A seed that names the same records again narrows nothing, so the
        # boundaries spent waiting for one to be ruled out still count.
        if self._release_ids() != previous_releases:
            self._boundaries = 0
        self._journal_seed(self._anchored, silence_window)
        return Seeded(
            previous_track_ref=previous_track_ref,
            changed=self.track_ref() != previous_track_ref,
            duration_learned=self._known_duration_ms() not in (None, duration_before),
            settled_learned=not was_settled and self.settled,
        )

    def _release_ids(self) -> frozenset[int]:
        anchored = self._anchored
        if anchored is None:
            return frozenset()
        return frozenset(reading.release.discogs_id for reading in anchored.readings)

    def _reaches(self, reading: Reading) -> bool:
        anchored = self._anchored
        return anchored is not None and any(
            anchored_reading.reached_by(reading)
            for anchored_reading in anchored.readings
        )

    def _journal_seed(
        self, anchored: _Anchored, silence_window: SilenceWindow | None
    ) -> None:
        reading = anchored.likeliest
        before_music = before_quiet = None
        if silence_window is not None:
            before_music = silence_window.before_music(anchored.started_at)
            before_quiet = silence_window.before_quiet(anchored.started_at)
        journal.write(
            entries.PlayheadSeeded(
                release_id=reading.release.discogs_id,
                position=reading.track.position,
                title=reading.track.title,
                started_t=journal.elapsed(anchored.started_at),
                duration_ms=reading.duration_ms,
                duration_source=reading.duration_source,
                before_music_ms=_ms(before_music),
                before_quiet_ms=_ms(before_quiet),
            )
        )
        if not self.settled:
            journal.write(
                entries.PlayheadUnsettled(
                    readings=len(anchored.readings), boundaries=self._boundaries
                )
            )

    def resume(self, *, now: float, music_since: float | None = None) -> ResumeVerdict:
        """``music_since`` is where the music that proved the resume began,
        which is where a local advance anchors the next track. ``now`` is the
        debounce later, and is what the verdict is judged at."""
        anchored = self._anchored
        if anchored is None:
            return ResumeVerdict(GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE)
        settled_readings = False
        if anchored.alternatives:
            verdict = self._ask_to_narrow(anchored)
            if verdict is not None:
                return verdict
            anchored = self._stop_narrowing(anchored)
            settled_readings = True
        verdict = self._advance(
            anchored, now=now, onset=now if music_since is None else music_since
        )
        return replace(verdict, settled_readings=settled_readings)

    def _ask_to_narrow(self, anchored: _Anchored) -> ResumeVerdict | None:
        self._boundaries += 1
        if self._boundaries > _MAX_UNSETTLED_BOUNDARIES:
            return None
        journal.write(
            entries.PlayheadUnsettled(
                readings=len(anchored.readings), boundaries=self._boundaries
            )
        )
        return ResumeVerdict(GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY)

    def _stop_narrowing(self, anchored: _Anchored) -> _Anchored:
        anchored = replace(anchored, alternatives=())
        self._anchored = anchored
        journal.write(entries.PlayheadSettled())
        return anchored

    def _advance(
        self, anchored: _Anchored, *, now: float, onset: float
    ) -> ResumeVerdict:
        reading = anchored.likeliest
        duration = reading.duration
        if duration is None:
            return ResumeVerdict(GapVerdict.SPURIOUS, ask=PlayheadAsk.VERIFY)
        elapsed_ms = anchored.elapsed_ms(now)
        if elapsed_ms < duration.ms * _RESUME_MIN_PLAYED_FRACTION:
            return ResumeVerdict(GapVerdict.SPURIOUS)
        if elapsed_ms < duration.ms * _RESUME_CONFIDENT_FRACTION:
            # A verify already spent stands only where the band it was spent
            # in is proven to be inside the track.
            verified = anchored.verified and reading.end_proven
            return ResumeVerdict(
                GapVerdict.SPURIOUS, ask=None if verified else PlayheadAsk.VERIFY
            )
        if not reading.end_proven:
            return ResumeVerdict(GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE)
        next_track = reading.release.track_after(reading.track)
        if next_track is None or next_track.side != reading.track.side:
            # The side's last track: past it is the run-out, and a local
            # advance across the side would leave the run-out undetectable.
            return ResumeVerdict(GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY)
        # A local advance is no identification, so nothing of the track
        # before is carried onto this one.
        self._anchored = _Anchored(
            started_at=onset,
            fingerprint_id=None,
            likeliest=replace(
                reading,
                track=next_track,
                match_similarity=None,
                seeded_duration_ms=None,
            ),
        )
        return ResumeVerdict(
            GapVerdict.REAL,
            advanced=True,
            ask=(
                None
                if next_track.duration_ms is not None
                else PlayheadAsk.ADVANCED_WITHOUT_DURATION
            ),
        )
