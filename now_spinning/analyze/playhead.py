from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, StrEnum, auto

from .. import journal
from ..collection.collection import Reading, Readings
from ..collection.release import Release, Track, TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot, TrackInfo
from .turntable import TrackEndDensity


class DurationSource(StrEnum):
    """Where a track's length came from. A ``TRACKLIST`` length is one
    Discogs lists, or one observed on this pressing and overlaid on it. A
    ``FINGERPRINT`` length is the identification's, adopted where the
    tracklist lists none, or where a side's last track played past the one it
    lists. The identifier may have matched another edit, so a moment it places
    inside the track may be the boundary. A ``LEARNED`` length is one a pressing
    filed elsewhere lent the tracklist, which may be another edit's, so it is
    trusted as a fingerprint's is."""

    TRACKLIST = "tracklist"
    FINGERPRINT = "fingerprint"
    LEARNED = "learned"
    NONE = "none"


@dataclass(frozen=True)
class TrackDuration:
    """A track's length and where it came from. Every source arms the timing
    model. Only a tracklist length proves where the track ends; the others
    prove nothing a resume would otherwise ask about."""

    ms: int
    source: DurationSource

    @property
    def proven(self) -> bool:
        return self.source is DurationSource.TRACKLIST


@dataclass(frozen=True)
class NowPlaying:
    release: Release
    track: Track
    started_at: float
    """On the monotonic time base, never the wall clock."""
    title_similarity: float | None = None
    fingerprint_id: str | None = None
    """The fingerprint that anchored started_at at the track's own start, and None where
    a local advance placed it or where the identification was a medley the track
    is a later part of, or a later part of a medley the track is."""
    seeded_duration_ms: int | None = None
    release_confirmed: bool = False
    """Identifications of two of its tracks fit this release alone."""
    identified_track: Track | None = None
    """The last track an identification named, where this one was only assumed to
    follow it."""

    @property
    def track_ref(self) -> TrackRef:
        return self.release.track_ref(self.track)

    def snapshot(
        self, *, play_offset_ms: int, settled: bool = True
    ) -> NowPlayingSnapshot:
        next_track = self.release.track_after(self.track)
        return NowPlayingSnapshot(
            release=self.release.info(),
            track=_track_info(self.track, self.duration_ms),
            play_offset_ms=play_offset_ms,
            fingerprint_id=self.fingerprint_id,
            title_similarity=self.title_similarity,
            next_track=None
            if next_track is None
            else _track_info(next_track, next_track.duration_ms),
            settled=settled,
        )

    @property
    def duration_ms(self) -> int | None:
        duration = self.duration
        return None if duration is None else duration.ms

    @property
    def duration(self) -> TrackDuration | None:
        return _duration_of(self.track, self.seeded_duration_ms)


def _duration_of(track: Track, seeded_ms: int | None) -> TrackDuration | None:
    if seeded_ms is not None:
        return TrackDuration(seeded_ms, DurationSource.FINGERPRINT)
    if track.duration_ms is None:
        return None
    if track.duration_learned:
        return TrackDuration(track.duration_ms, DurationSource.LEARNED)
    return TrackDuration(track.duration_ms, DurationSource.TRACKLIST)


@dataclass(frozen=True)
class SilenceWindow:
    since: float
    until: float

    def before_music(self, started_at: float) -> float | None:
        if self.since <= started_at < self.until:
            return self.until - started_at
        return None

    def before_silence(self, started_at: float) -> float | None:
        if started_at < self.since:
            return self.since - started_at
        return None


@dataclass(frozen=True)
class Seeded:
    previous_track_ref: TrackRef | None
    changed: bool
    duration_untold: bool
    """The track's duration is one the sinks were not told: there was none, or the
    identifier's own length displaced the tracklist's."""
    narrowed: bool
    """The seed narrowed several readings to one."""


@dataclass(frozen=True)
class _Reading:
    release: Release
    track: Track
    title_similarity: float | None
    seeded_duration_ms: int | None
    medley_part: int | None = None
    """Set where the identification and the track are a medley and one of its parts:
    which part. The medley's length is not the track's, and the identifier measures its
    play offset from the start of the medley it named, so a part after the first is
    anchored some unknown length of earlier parts away from the track's own start."""
    identified_track: Track | None = None
    """The last track an identification named, where this one was only assumed to
    follow it."""

    @classmethod
    def of(
        cls,
        reading: Reading,
        identification: Identification,
        *,
        previous: _Reading | None,
        played_ms: int,
    ) -> _Reading:
        """``previous`` is the reading of the same track the playhead held, and
        ``played_ms`` how far into that track it was, 0 where there is none."""
        return cls(
            release=reading.release,
            track=reading.track,
            title_similarity=reading.title_similarity,
            seeded_duration_ms=_seeded_duration_ms(
                reading, identification, previous=previous, played_ms=played_ms
            ),
            medley_part=reading.medley_part,
        )

    @property
    def track_ref(self) -> TrackRef:
        return self.release.track_ref(self.track)

    @property
    def end_proven(self) -> bool:
        """Whether ``started_at`` plus the duration is where the track ends: a
        published length, from an anchor at the track's own start."""
        duration = self.duration
        return duration is not None and duration.proven and self.anchored_at_start

    @property
    def anchored_at_start(self) -> bool:
        """Whether the identifier's play offset was measured from the track's
        own start, which a medley part after the first is not."""
        return self.medley_part in (None, 0)

    @property
    def duration_source(self) -> DurationSource:
        duration = self.duration
        return DurationSource.NONE if duration is None else duration.source

    @property
    def identified_track_ref(self) -> TrackRef:
        return self.release.track_ref(self.identified_track or self.track)

    def reached_by(self, reading: Reading) -> bool:
        return _reaches(reading, self.release, self.track, self.identified_track)

    @property
    def on_last_side(self) -> bool:
        track = self.track
        if not track.side:
            # A tracklist with no side letters says nothing of where a side
            # turns, so only its last track is sure to be on the last.
            return self.release.next_on_side(track) is None
        return track.side == self.release.sides[-1]

    def at_end_of_side(self, elapsed_ms: int) -> bool:
        if self.release.next_on_side(self.track) is not None:
            return False
        if self.duration_ms is None:
            return self.identified_track is None
        return self.near_track_end(elapsed_ms)

    def near_track_end(self, elapsed_ms: int) -> bool:
        duration_ms = self.duration_ms
        return (
            duration_ms is not None and elapsed_ms >= duration_ms * _NEAR_END_FRACTION
        )

    @property
    def duration_ms(self) -> int | None:
        duration = self.duration
        return None if duration is None else duration.ms

    @property
    def duration(self) -> TrackDuration | None:
        return _duration_of(self.track, self.seeded_duration_ms)


def _seeded_duration_ms(
    reading: Reading,
    identification: Identification,
    *,
    previous: _Reading | None,
    played_ms: int,
) -> int | None:
    identified_ms = identification.duration_ms
    if reading.medley_part is not None:
        return None
    track = reading.track
    # A learned length is another pressing's, and the identifier measured the
    # performance that fingerprinted on the platter.
    if track.duration_ms is None or track.duration_learned:
        return identified_ms or None
    # Earlier on the side, a resume past the published duration is the next
    # track. An unproven duration would ask the identifier there instead, and
    # tell the sinks of that track late.
    if reading.release.next_on_side(track) is not None:
        return None
    if _disproves(identification, track.duration_ms, played_ms=played_ms):
        return identified_ms
    return None if previous is None else previous.seeded_duration_ms


def _disproves(
    identification: Identification, published_ms: int, *, played_ms: int
) -> bool:
    identified_ms = identification.duration_ms
    play_offset_ms = identification.play_offset_ms
    if identified_ms is None or play_offset_ms is None:
        return False
    # The play offset alone may be another edit's, so the playhead's own count
    # has to be past the published duration too.
    return (
        published_ms < min(played_ms, play_offset_ms)
        and play_offset_ms < identified_ms
        and identified_ms > published_ms * _DISPROVED_FRACTION
    )


@dataclass(frozen=True)
class _Anchored:
    started_at: float
    fingerprint_id: str | None
    likeliest: _Reading
    alternatives: tuple[_Reading, ...] = ()
    verified: bool = False
    """The identifier has confirmed the likeliest reading since this anchor was set.
    Where the track's end is proven that is the one verify a track gets. Anywhere else
    it proves nothing, so every resume past half the duration asks."""
    release_confirmed: bool = False
    """Identifications of two of its tracks fit the likeliest reading's release
    alone."""

    @property
    def readings(self) -> tuple[_Reading, ...]:
        return (self.likeliest, *self.alternatives)

    def reading_of(self, track_ref: TrackRef) -> _Reading | None:
        return next(
            (reading for reading in self.readings if reading.track_ref == track_ref),
            None,
        )

    def elapsed_ms(self, now: float) -> int:
        return max(0, int((now - self.started_at) * 1000))

    def now_playing(self) -> NowPlaying:
        return NowPlaying(
            release=self.likeliest.release,
            track=self.likeliest.track,
            started_at=self.started_at,
            title_similarity=self.likeliest.title_similarity,
            fingerprint_id=self.fingerprint_id,
            seeded_duration_ms=self.likeliest.seeded_duration_ms,
            release_confirmed=self.release_confirmed,
            identified_track=self.likeliest.identified_track,
        )


class GapVerdict(Enum):
    SPURIOUS = auto()
    REAL = auto()
    UNDECIDED = auto()


class PlayheadAsk(StrEnum):
    ARBITRATE = "arbitrate"
    REIDENTIFY = "reidentify"
    VERIFY = "verify"
    ADVANCED_WITHOUT_DURATION = "advanced_without_duration"


@dataclass(frozen=True)
class ResumeVerdict:
    gap: GapVerdict
    advanced: bool = False
    ask: PlayheadAsk | None = None


class Playhead:
    def __init__(self) -> None:
        self._anchored: _Anchored | None = None
        self._boundaries = 0
        self._overrun_track_ref: TrackRef | None = None

    def next_track_ref(self) -> TrackRef | None:
        track_ref = self.track_ref()
        return None if track_ref is None else track_ref.successor()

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

    def earlier_on_side(self) -> tuple[TrackInfo, ...]:
        now_playing = self.now_playing
        if now_playing is None:
            return ()
        return tuple(
            _track_info(track, track.duration_ms)
            for track in now_playing.release.earlier_on_side(now_playing.track)
        )

    @property
    def now_playing(self) -> NowPlaying | None:
        return None if self._anchored is None else self._anchored.now_playing()

    def offset_ms(self, *, now: float) -> int:
        return 0 if self._anchored is None else self._anchored.elapsed_ms(now)

    def mark_verified(self) -> None:
        """The identifier confirmed the anchored track. The next resume inside
        the verify band asks nothing, where the duration is proof of where the
        band lies."""
        if self._anchored is not None:
            self._anchored = replace(self._anchored, verified=True)

    def reset(self) -> None:
        journal.write(entries.PlayheadReset())
        self._anchored = None
        self._boundaries = 0
        self._overrun_track_ref = None

    def at_end_of_side(self, *, now: float) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed_ms = anchored.elapsed_ms(now)
        return all(reading.at_end_of_side(elapsed_ms) for reading in anchored.readings)

    def on_last_side(self) -> bool:
        anchored = self._anchored
        if anchored is None:
            return False
        return all(reading.on_last_side for reading in anchored.readings)

    def near_track_end(self, *, now: float) -> bool:
        # Any reading, unlike at_end_of_side: this arms a gap rule whose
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

        A start the fingerprint places inside the silence is the offset of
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
        likeliest = self._anchor_reading(
            kept_readings.likeliest, identification, now=now
        )
        self._anchored = _Anchored(
            started_at=now - (identification.play_offset_ms or 0) / 1000.0,
            fingerprint_id=identification.fingerprint_id
            if likeliest.anchored_at_start
            else None,
            likeliest=likeliest,
            alternatives=tuple(
                self._anchor_reading(reading, identification, now=now)
                for reading in kept_readings.alternatives
            ),
            release_confirmed=not kept_readings.alternatives
            and self._confirms_release(likeliest),
        )
        # A seed onto the same releases again narrows nothing, so the
        # boundaries spent waiting for one to be ruled out still count.
        if self._release_ids() != previous_releases:
            self._boundaries = 0
        self._journal_seed(self._anchored, silence_window)
        return Seeded(
            previous_track_ref=previous_track_ref,
            changed=self.track_ref() != previous_track_ref,
            duration_untold=self._known_duration_ms() not in (None, duration_before),
            narrowed=not was_settled and self.settled,
        )

    def _confirms_release(self, reading: _Reading) -> bool:
        anchored = self._anchored
        if anchored is None or all(
            held.release.discogs_id != reading.release.discogs_id
            for held in anchored.readings
        ):
            return False
        # The same track named again fits every release it fit before.
        return anchored.release_confirmed or all(
            held.identified_track_ref != reading.track_ref for held in anchored.readings
        )

    def _anchor_reading(
        self, reading: Reading, identification: Identification, *, now: float
    ) -> _Reading:
        anchored = self._anchored
        track_ref = reading.release.track_ref(reading.track)
        previous = None if anchored is None else anchored.reading_of(track_ref)
        played_ms = (
            0 if anchored is None or previous is None else anchored.elapsed_ms(now)
        )
        return _Reading.of(
            reading, identification, previous=previous, played_ms=played_ms
        )

    def track_ref(self) -> TrackRef | None:
        return None if self._anchored is None else self._anchored.likeliest.track_ref

    def _release_ids(self) -> frozenset[int]:
        anchored = self._anchored
        if anchored is None:
            return frozenset()
        return frozenset(reading.release.discogs_id for reading in anchored.readings)

    def _known_duration_ms(self) -> int | None:
        return None if self._anchored is None else self._anchored.likeliest.duration_ms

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
        before_music = before_silence = None
        if silence_window is not None:
            before_music = silence_window.before_music(anchored.started_at)
            before_silence = silence_window.before_silence(anchored.started_at)
        journal.write(
            entries.PlayheadSeeded(
                release_id=reading.release.discogs_id,
                position=reading.track.position,
                title=reading.track.title,
                started_t=journal.elapsed(anchored.started_at),
                duration_ms=reading.duration_ms,
                duration_source=reading.duration_source,
                release_confirmed=anchored.release_confirmed or None,
                before_music_ms=_ms(before_music),
                before_silence_ms=_ms(before_silence),
            )
        )
        if not self.settled:
            journal.write(
                entries.PlayheadUnsettled(
                    readings=len(anchored.readings), boundaries=self._boundaries
                )
            )

    @property
    def settled(self) -> bool:
        return self._anchored is None or not self._anchored.alternatives

    def resume(
        self, *, now: float, music_since: float, needle_lifted: bool
    ) -> ResumeVerdict:
        """``music_since`` is where the music that proved the resume began,
        which is where a local advance anchors the next track. ``now`` is the
        debounce later, and is what the verdict is judged at.
        ``needle_lifted`` is a silence that reached the noise floor: the needle
        was lifted and put down again, maybe elsewhere, so a resume inside the
        track verifies it."""
        offset_ms = self.offset_ms(now=now)
        duration_ms = self._known_duration_ms()
        resume_verdict = self._judge_resume(now=now, music_since=music_since)
        if (
            needle_lifted
            and resume_verdict.gap is GapVerdict.SPURIOUS
            and resume_verdict.ask is None
        ):
            resume_verdict = replace(resume_verdict, ask=PlayheadAsk.VERIFY)
        reading = None if self._anchored is None else self._anchored.likeliest
        journal.write(
            entries.PlayheadResume(
                gap=resume_verdict.gap.name.lower(),
                advanced=resume_verdict.advanced,
                ask=resume_verdict.ask,
                offset_ms=offset_ms,
                duration_ms=duration_ms,
                release_id=None if reading is None else reading.release.discogs_id,
                position=None if reading is None else reading.track.position,
            )
        )
        return resume_verdict

    def _judge_resume(self, *, now: float, music_since: float) -> ResumeVerdict:
        anchored = self._anchored
        if anchored is None:
            return ResumeVerdict(GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE)
        if anchored.alternatives:
            # Still telling the readings apart: the identifier is asked at
            # the boundary, and the playhead stays where it is.
            return ResumeVerdict(GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY)
        return self._advance(anchored, now=now, onset=music_since)

    def _advance(
        self, anchored: _Anchored, *, now: float, onset: float
    ) -> ResumeVerdict:
        reading = anchored.likeliest
        duration = reading.duration
        elapsed_ms = anchored.elapsed_ms(now)
        if reading.identified_track is not None:
            # The track before may still be playing, so its end may be this gap
            # however far the assumed track has played.
            past_end = (
                duration is None
                or elapsed_ms >= duration.ms * _RESUME_CONFIDENT_FRACTION
            )
            return ResumeVerdict(
                GapVerdict.UNDECIDED,
                ask=PlayheadAsk.ARBITRATE if past_end else PlayheadAsk.VERIFY,
            )
        if duration is None:
            return ResumeVerdict(GapVerdict.SPURIOUS, ask=PlayheadAsk.VERIFY)
        if elapsed_ms < duration.ms * _RESUME_MIN_PLAYED_FRACTION:
            return ResumeVerdict(GapVerdict.SPURIOUS)
        if elapsed_ms < duration.ms * _RESUME_CONFIDENT_FRACTION:
            if not reading.end_proven:
                # Neither another edit's duration nor an anchor partway into a
                # medley places this track's end, so the gap may be the boundary.
                return ResumeVerdict(GapVerdict.UNDECIDED, ask=PlayheadAsk.VERIFY)
            return ResumeVerdict(
                GapVerdict.SPURIOUS,
                ask=None if anchored.verified else PlayheadAsk.VERIFY,
            )
        if not reading.end_proven:
            return ResumeVerdict(GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE)
        next_track = reading.release.next_on_side(reading.track)
        if next_track is None:
            # The side's last track: past it is the run-out, and a local
            # advance across the side would leave the run-out undetectable.
            return ResumeVerdict(GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY)
        self._anchored = _anchored_onto(next_track, anchored, onset=onset)
        return ResumeVerdict(
            GapVerdict.REAL,
            advanced=True,
            ask=(
                None
                if next_track.duration_ms is not None
                else PlayheadAsk.ADVANCED_WITHOUT_DURATION
            ),
        )

    def assume_next_track(self, *, music_since: float) -> None:
        """Moves onto the side's next track, where there is one, without an
        identification naming it."""
        anchored = self._anchored
        if anchored is None or anchored.alternatives:
            return
        reading = anchored.likeliest
        next_track = reading.release.next_on_side(reading.track)
        if next_track is None:
            return
        self._anchored = _anchored_onto(
            next_track,
            anchored,
            onset=music_since,
            identified_track=reading.identified_track or reading.track,
        )
        journal.write(
            entries.PlayheadAssumed(
                release_id=reading.release.discogs_id,
                position=next_track.position,
                title=next_track.title,
                started_t=journal.elapsed(music_since),
            )
        )

    def settle_readings(self) -> bool:
        """Counts one more boundary the readings could not be told apart at,
        and past the last one takes the likeliest as right. True when this
        boundary settled them, which the sinks are owed a correction for."""
        anchored = self._anchored
        if anchored is None or not anchored.alternatives:
            return False
        self._boundaries += 1
        if self._boundaries <= _MAX_UNSETTLED_BOUNDARIES:
            journal.write(
                entries.PlayheadUnsettled(
                    readings=len(anchored.readings), boundaries=self._boundaries
                )
            )
            return False
        self._anchored = replace(anchored, alternatives=())
        journal.write(entries.PlayheadSettled())
        return True

    def overrun(
        self,
        *,
        now: float,
        max_overrun_s: float,
        track_end_density: TrackEndDensity | None,
    ) -> float | None:
        """Where a clip begins, the first time the tracked track plays
        ``max_overrun_s`` past its duration with no gap seen, and None
        otherwise. The clip begins where the track should have ended, so it
        holds the track that followed and none of the fade before it."""
        now_playing = self.now_playing
        if now_playing is None or now_playing.duration_ms is None:
            return None
        if self._overrun_track_ref == now_playing.track_ref:
            return None
        offset_ms = self.offset_ms(now=now)
        if offset_ms <= now_playing.duration_ms + max_overrun_s * 1000:
            return None
        journal.write(
            entries.PlayheadOverrun(
                position=now_playing.track.position,
                title=now_playing.track.title,
                offset_ms=offset_ms,
                duration_ms=now_playing.duration_ms,
                overrun_s=max_overrun_s,
                music_fraction=track_end_density and round(track_end_density.music, 2),
                audible_fraction=track_end_density
                and round(track_end_density.audible, 2),
            )
        )
        self._overrun_track_ref = now_playing.track_ref
        return now_playing.started_at + now_playing.duration_ms / 1000


def _anchored_onto(
    track: Track,
    anchored: _Anchored,
    *,
    onset: float,
    identified_track: Track | None = None,
) -> _Anchored:
    """No identification named the track, so nothing of the one before is carried
    onto it but what is known of the release."""
    return _Anchored(
        started_at=onset,
        fingerprint_id=None,
        likeliest=replace(
            anchored.likeliest,
            track=track,
            title_similarity=None,
            seeded_duration_ms=None,
            identified_track=identified_track,
        ),
        release_confirmed=anchored.release_confirmed,
    )


def _track_info(track: Track, duration_ms: int | None) -> TrackInfo:
    return TrackInfo(
        side=track.side,
        position=track.position,
        index=track.index,
        title=track.title,
        duration_ms=duration_ms,
    )


_NEAR_END_FRACTION = 0.8


def _ms(seconds: float | None) -> int | None:
    return None if seconds is None else round(seconds * 1000)


# Fractions of the expected duration. A resume before the first is a quiet
# passage inside the track. One past the second is the next track. Between
# them a quiet tail reads as a gap well before the track's end, so an
# identification verifies.
_RESUME_MIN_PLAYED_FRACTION = 0.5
_RESUME_CONFIDENT_FRACTION = 0.95

# Within 5% a published duration stands, as it does against an observed one.
_DISPROVED_FRACTION = 1.05

_MAX_UNSETTLED_BOUNDARIES = 3
"""Two releases sharing several titles never narrow, and each boundary left in the side
would cost an identify call."""


def reachable_from(reading: Reading, now_playing: NowPlaying) -> bool:
    return _reaches(
        reading, now_playing.release, now_playing.track, now_playing.identified_track
    )


def _reaches(
    reading: Reading, release: Release, track: Track, identified_track: Track | None
) -> bool:
    """Whether the reading is the track, the next one, or one since the last
    identified, which an assumed track may have run ahead of."""
    first = identified_track or track
    return (
        reading.release.discogs_id == release.discogs_id
        and first.index <= reading.track.index <= track.index + 1
    )
