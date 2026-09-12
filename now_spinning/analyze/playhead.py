"""Local playhead: follow the tracklist between identifications.

After one identification seeds the current track and play offset, the
playhead advances locally: a gap resume steps to the next track, the side's end
becomes a run-out expectation, and a flip follows. When what is playing stops
fitting the model (a resume that doesn't fit the timing, or a fresh needle
drop), it flags a re-identify for a fresh call.

Where the needle is may be more than one place at once. A song pressed on two
records that are both on the shelf, or twice on one record, gives the
collection no way to say which of them the needle is in, and the identifier
cannot settle it either: it names recordings, not pressings, and the same
recording is under both sleeves. What separates them is what plays next. So an
identification seeds every reading it could be, and the next one narrows them:
a reading that cannot explain the new track is dropped.

The readings share one anchor, because they are all seeded from one
identification at one moment and none of them advances while more than one
remains. They differ only in which record and track they name. Above this,
one playhead is still what a caller sees, answering as the likeliest reading,
so no layer above learns that a record was ever in doubt.

Two rules follow from holding several. A resume is never advanced locally
while more than one remains, because advancing means reading a tracklist and
which tracklist to read is the question; the resume asks for an identification
instead, since that is the evidence that narrows. And nothing is written down
against a reading that may be wrong, which is what ``settled`` is for.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, auto

from .. import journal
from ..collection.collection import Match, Readings
from ..collection.release import Release, Track, TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot, ReleaseInfo, TrackInfo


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
    # The duration the identification supplied where the tracklist published
    # none. Beside the track rather than written into it, so the track stays
    # as Discogs published it and a reader can tell the two apart.
    seeded_duration_ms: int | None = None

    @property
    def duration_ms(self) -> int | None:
        """The duration in force: the published one, else the seeded one."""
        return _duration_in_force(self.track, self.seeded_duration_ms)

    def snapshot(self, *, play_offset_ms: int) -> NowPlayingSnapshot:
        """A frozen view of this context at one playhead moment."""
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
# Boundaries an unsettled playhead may cross before the likeliest reading is
# taken as right. Two releases sharing several titles would otherwise never
# narrow, and every boundary left in the side would spend an identify call on
# a question nothing is going to answer.
_MAX_UNSETTLED_BOUNDARIES = 3


def reachable_from(match: Match, playing: NowPlaying) -> bool:
    """Whether the needle could have got from ``playing`` to ``match``.

    The track it is on or the one after it, on the record it is already
    reading. Anywhere else is a different record or a needle that jumped.
    """
    return _reaches(match, playing.release, playing.track)


def _reaches(match: Match, release: Release, track: Track) -> bool:
    return (
        match.release.discogs_id == release.discogs_id
        and 0 <= match.track.index - track.index <= 1
    )


class GapProven(Enum):
    """What a resume proved about the quiet before it."""

    # The quiet was a passage inside the track that is still playing, so
    # externally nothing happened and neither event goes out.
    SPURIOUS = auto()
    # A boundary: the gap and the resume behind it are both real.
    REAL = auto()
    # Local tracking cannot say which, and an identification can. Both events
    # wait for it.
    UNDECIDED = auto()


@dataclass(frozen=True)
class Resume:
    """What music returning after a gap means for the playhead.

    ``gap`` is what the resume proved about the quiet before it. ``advanced``
    is whether the playhead stepped onto the next track, which is what closes
    one observed duration and opens the next, and which only a real gap ever
    is. ``ask`` is why the identifier should be asked, or None where local
    tracking settled it on its own.
    """

    gap: GapProven
    advanced: bool = False
    ask: str | None = None


@dataclass(frozen=True)
class QuietWindow:
    """The stretch of quiet that music has just come back from, from where the
    quiet began to where the music did.

    A fingerprint's play offset can place a track's start inside it, before
    any music was audible, and the span and the end-of-side signal run long by
    the difference. What is measured here is that difference, and the anchor is
    left where the fingerprint put it: the window's own end is a level crossing
    and a debounce, which lag a soft attack by as much as the error being
    measured. A record whose starts fall inside the quiet every time is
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


@dataclass(frozen=True)
class _Reading:
    """One record and track the needle could be in.

    Everything a reading of the same anchor can disagree about, and nothing
    else: the moment the track began and the fingerprint behind it belong to
    the identification that seeded them all.
    """

    release: Release
    track: Track
    match_similarity: float | None
    # The duration the identification supplied where the tracklist published
    # none. It may have matched a different edit, so it arms the timing model
    # but never advances tracks locally.
    seeded_duration_ms: int | None

    @classmethod
    def of(cls, match: Match, ident: Identification) -> _Reading:
        """The reading an identification makes of one match.

        Where Discogs left the duration blank and the identification knows the
        recording's, it is adopted: without one the whole timing model (the
        verify bands, the near-end gap rule, the overrun check) is disarmed.
        Kept beside the track, so the tracklist stays as Discogs published it.
        """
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
        """The duration in force: the published one, else the seeded one."""
        return _duration_in_force(self.track, self.seeded_duration_ms)

    @property
    def duration_source(self) -> str:
        """Where the duration arming the timing model came from.

        Cached observed durations reach the tracklist before the playhead sees
        it and are trusted the same way, so they read as ``tracklist`` here.
        """
        if self.track.duration_ms is not None:
            return "tracklist"
        return "none" if self.seeded_duration_ms is None else "fingerprint"

    def reached_by(self, match: Match) -> bool:
        """Whether ``match`` is where this reading's needle could have got to."""
        return _reaches(match, self.release, self.track)

    def near_track_end(self, elapsed_ms: int) -> bool:
        """True once the needle is close to the track's expected end."""
        duration = self.duration_ms
        return duration is not None and elapsed_ms >= duration * _NEAR_END_FRACTION

    def at_end_of_side(self, elapsed_ms: int) -> bool:
        """True in the tail of the side's last track, where run-out is plausible.

        The track scope alone is too coarse: the last track can have quiet
        passages of its own, and arming run-out detection from its first second
        misreads them as the run-out groove. So the needle must also sit near
        the track's end, unless the duration is unknown, when the whole track
        counts.
        """
        after = self.release.track_after(self.track)
        if after is not None and after.side == self.track.side:
            return False
        if self.duration_ms is None:
            return True
        return self.near_track_end(elapsed_ms)

    def at_end_of_record(self, elapsed_ms: int) -> bool:
        """True where the side playing out is the last one on the record.

        A side letter orders the sides, so the last is the highest of them.
        A tracklist with no side letters at all (a CD-style one, which the
        vinyl filter mostly keeps out) is one side, and its end is the
        record's end.
        """
        if not self.at_end_of_side(elapsed_ms):
            return False
        sides = {track.side for track in self.release.tracks}
        return self.track.side == max(sides)


@dataclass(frozen=True)
class _Anchored:
    """Where the needle is: one anchor, and every reading of it.

    An anchor with no reading of it is nothing playing, so the likeliest
    reading is held apart from the rest: a playhead that has one of these has
    a track, a start and a fingerprint together, and none of the three can be
    left over from a record that is no longer on.

    ``alternatives`` is what the collection could not tell the likeliest from,
    in its own order, and being empty is what ``settled`` means.
    """

    started_at: float
    fingerprint_id: str | None
    likeliest: _Reading
    alternatives: tuple[_Reading, ...] = ()

    @property
    def readings(self) -> tuple[_Reading, ...]:
        """Every reading, likeliest first."""
        return (self.likeliest, *self.alternatives)

    def elapsed_ms(self, now: float) -> int:
        """How far into the current track the needle is."""
        return max(0, int((now - self.started_at) * 1000))

    def now_playing(self) -> NowPlaying:
        """The track being played, as the likeliest reading has it."""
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
    """What a seed changed.

    ``previous`` is the track the playhead held in the instant before, and
    ``changed`` whether the seed moved it off that track. ``duration_learned``
    is whether the seed supplied a duration the track lacked: a seed onto
    the track already held can still change what a sink can do with it, so
    the track alone does not say whether the seed is worth reporting.
    """

    previous: TrackRef | None
    changed: bool
    duration_learned: bool


class Playhead:
    """Where the needle is, as everything above the tracklist asks it.

    One or more readings of one anchor, likeliest first. A caller is answered
    with the likeliest, except where a wrong answer costs more than a late
    one, and those are the two signals that read the tracklist ahead.
    """

    def __init__(self) -> None:
        # Nothing playing, or the anchor and every reading of it together.
        self._anchored: _Anchored | None = None
        # The track a fingerprint last confirmed the needle was already on.
        # Further ambiguous resumes on that track are same-track without
        # asking again.
        self._verified_same: TrackRef | None = None
        # Boundaries crossed since the last seed while more than one reading
        # remained.
        self._boundaries = 0

    # -- answered as the likeliest reading ------------------------------------

    @property
    def now_playing(self) -> NowPlaying | None:
        """The track being played, as the likeliest reading has it."""
        return None if self._anchored is None else self._anchored.now_playing()

    @property
    def settled(self) -> bool:
        """Whether one reading is left, so what it says can be relied on.

        False while several remain: the snapshot is still the likeliest of
        them, but nothing may be written down against it.
        """
        return self._anchored is None or not self._anchored.alternatives

    def playhead_ms(self, *, now: float) -> int:
        """How far into the current track the needle is."""
        return 0 if self._anchored is None else self._anchored.elapsed_ms(now)

    def context(self) -> TrackRef | None:
        """Which track the needle is on."""
        return None if self._anchored is None else self._anchored.likeliest.ref

    def next_context(self) -> TrackRef | None:
        """Which track follows it: what an ambiguous fingerprint taken near a
        boundary is as likely to have caught."""
        context = self.context()
        return None if context is None else context.successor()

    def _duration_known(self) -> bool:
        """Whether the current track has a duration to time anything against.

        Without one the verify bands, the near-end gap rule and the overrun
        check are all disarmed, which is a question about the playhead rather
        than about a track someone went and fetched.
        """
        return (
            self._anchored is not None
            and self._anchored.likeliest.duration_ms is not None
        )

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        """What the sinks are told is playing, advanced to ``now``.

        Past the track's published end included. The offset is what a sink
        derives the track's start from, and a start derived from an offset
        held at the duration is late by however far the playhead overran:
        a short intro identified after it ended was written down as
        starting nine seconds after it did. Whatever draws a bar clamps.
        """
        playing = self.now_playing
        if playing is None:
            return None
        return playing.snapshot(play_offset_ms=self.playhead_ms(now=now))

    def mark_verified(self, ref: TrackRef | None) -> None:
        """Record that a fingerprint confirmed the needle is on ``ref``."""
        self._verified_same = ref

    def _verified_here(self) -> bool:
        """Whether a fingerprint confirmed the track the needle is on now."""
        return self._verified_same is not None and self._verified_same == self.context()

    def reset(self) -> None:
        """Forget where the needle was; nothing is playing."""
        self._anchored = None
        self._verified_same = None
        self._boundaries = 0

    # -- where the readings must agree ----------------------------------------

    def at_end_of_side(self, *, now: float) -> bool:
        """Whether the side's last track has played out, where every reading
        agrees that it has.

        An end of side declared wrongly turns an inter-track gap into a
        run-out and ends the playback, and the readings disagree about it
        exactly when they put the needle on different sides. Waiting costs a
        late end of side; guessing costs a side cut off mid-play.
        """
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return all(reading.at_end_of_side(elapsed) for reading in anchored.readings)

    def at_end_of_record(self, *, now: float) -> bool:
        """Whether the side that has played out is the record's last, where
        every reading agrees that it is.

        Two readings of one record can be pressed across a different number
        of sides, so agreeing on the end of a side is no agreement about the
        end of the record. What follows a wrong answer is a recommendation
        for a record still playing.
        """
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return all(reading.at_end_of_record(elapsed) for reading in anchored.readings)

    def near_track_end(self, *, now: float) -> bool:
        """Whether any reading has the needle near enough a track's end to arm
        the looser gap rule.

        This one arms a rule rather than concluding anything, and a gap caught
        wrongly is held until a resume proves it real. So the readings need not
        agree: a boundary missed is the worse error here, because a boundary is
        what narrows them.
        """
        anchored = self._anchored
        if anchored is None:
            return False
        elapsed = anchored.elapsed_ms(now)
        return any(reading.near_track_end(elapsed) for reading in anchored.readings)

    # -- seeding from an identification ---------------------------------------

    def seed(
        self,
        readings: Readings,
        ident: Identification,
        *,
        now: float,
        quiet: QuietWindow | None = None,
    ) -> Seeded:
        """Take an identification as the anchor, keeping every reading it
        could still be.

        A reading no remaining one could have reached is dropped, which is
        what narrows: the record with no such track, or with it somewhere the
        needle could not have got to. When that leaves nothing, the
        identification is about a record none of the readings was following,
        so they start again from it.

        ``quiet`` is the stretch the music just resumed from, where there is
        one, which the anchor is measured against rather than moved by.

        Returns what the seed changed, read here against the instant before
        it was applied rather than by a caller remembering to look first.
        """
        previous = self.context()
        duration_was_known = self._duration_known()
        narrowed = Readings.of(
            tuple(match for match in readings.all if self._reaches(match))
        )
        kept = readings if narrowed is None else narrowed
        self._anchored = _Anchored(
            # The start of the track is "now minus how far in the
            # identification found us". An offset measured against another
            # edit falls before the music, which is recorded rather than
            # corrected: every reference the signal offers is a threshold
            # crossing, and a soft attack crosses one later than it begins.
            started_at=now - (ident.play_offset_ms or 0) / 1000.0,
            fingerprint_id=ident.fingerprint_id,
            likeliest=_Reading.of(kept.likeliest, ident),
            alternatives=tuple(
                _Reading.of(match, ident) for match in kept.alternatives
            ),
        )
        self._boundaries = 0
        # What a fingerprint confirmed was about the reading this one replaces.
        # The caller marks the new one verified where this answer confirmed it.
        self._verified_same = None
        self._journal_seed(self._anchored, quiet)
        return Seeded(
            previous=previous,
            changed=self.context() != previous,
            duration_learned=not duration_was_known and self._duration_known(),
        )

    def _reaches(self, match: Match) -> bool:
        """Whether any reading could have got the needle to ``match``."""
        anchored = self._anchored
        return anchored is not None and any(
            reading.reached_by(match) for reading in anchored.readings
        )

    def _journal_seed(self, anchored: _Anchored, quiet: QuietWindow | None) -> None:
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

    # -- advancing ------------------------------------------------------------

    def advance_on_resume(self, *, now: float) -> Resume:
        """What music returning after a gap means for the playhead.

        While more than one reading remains, advancing would step along a
        tracklist and which one is the question. An identification is the
        evidence that narrows them, so the resume asks for one rather than
        picking a tracklist and stepping along it.
        """
        anchored = self._anchored
        if anchored is None:
            # Nothing is being tracked, so the quiet could be anything.
            return Resume(GapProven.UNDECIDED, ask="arbitrate")
        if anchored.alternatives:
            asking = self._ask_to_narrow(anchored)
            if asking is not None:
                return asking
            anchored = self._stop_narrowing(anchored)
        return self._advance(anchored, now=now)

    def _ask_to_narrow(self, anchored: _Anchored) -> Resume | None:
        """The resume that asks for the identification, while asking is still
        worth the call it costs. None once the boundaries are spent."""
        self._boundaries += 1
        if self._boundaries > _MAX_UNSETTLED_BOUNDARIES:
            return None
        journal.write(
            entries.PlayheadUnsettled(
                readings=len(anchored.readings), boundaries=self._boundaries
            )
        )
        return Resume(GapProven.REAL, ask="reidentify")

    def _stop_narrowing(self, anchored: _Anchored) -> _Anchored:
        """Take the likeliest reading as right: nothing has told these apart
        and nothing is going to."""
        settled = replace(anchored, alternatives=())
        self._anchored = settled
        journal.write(entries.PlayheadSettled())
        return settled

    def _advance(self, anchored: _Anchored, *, now: float) -> Resume:
        """Judge a resume against the one reading left; advance when confident."""
        reading = anchored.likeliest
        duration_ms = reading.duration_ms
        if duration_ms is None:
            # No timing model to judge against. The track stands, and an
            # identification says whether it should have.
            return Resume(GapProven.SPURIOUS, ask="verify")
        elapsed_ms = anchored.elapsed_ms(now)
        if elapsed_ms < duration_ms * _RESUME_MIN_PLAYED_FRACTION:
            # Well before the track's expected end: a quiet bridge.
            return Resume(GapProven.SPURIOUS)
        if elapsed_ms < duration_ms * _RESUME_CONFIDENT_FRACTION:
            # Probably the same track, near enough its end to be worth
            # confirming. A fingerprint that already confirmed this track
            # answers every later ambiguity on it, so it is not asked twice.
            return Resume(
                GapProven.SPURIOUS, ask=None if self._verified_here() else "verify"
            )
        if reading.track.duration_ms is None:
            # Past the expected end of a seeded duration, which may belong to
            # a different edit: probably the next track, but an identification
            # is what can say.
            return Resume(GapProven.UNDECIDED, ask="arbitrate")
        nxt = reading.release.track_after(reading.track)
        if nxt is None:
            # Past the last track: the playhead has left the side.
            return Resume(GapProven.REAL, ask="reidentify")
        # A local advance is not an identification: the previous track's
        # fingerprint and match similarity would be stale in the payload. Null
        # until an identification confirms this track.
        self._anchored = _Anchored(
            started_at=now,
            fingerprint_id=None,
            likeliest=replace(
                reading, track=nxt, match_similarity=None, seeded_duration_ms=None
            ),
        )
        # Advanced into a track with no duration: nothing to track locally
        # with, so its one identify is spent now. The seed adopts the
        # identified duration and re-arms the timing model.
        return Resume(
            GapProven.REAL,
            advanced=True,
            ask=None if nxt.duration_ms is not None else "advanced_without_duration",
        )
