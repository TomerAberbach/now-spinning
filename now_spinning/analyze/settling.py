"""Several readings of what is on the platter, narrowed until one is left.

A song pressed on two records that are both on the shelf, or twice on one
record, gives the collection no way to say which of them the needle is in.
The identifier cannot settle it either: it names recordings, not pressings,
and the same recording is under both sleeves. What separates them is what
plays next.

So every reading is kept, and each identification narrows them: a reading
that cannot explain the new track is dropped. Above this, one playhead is
still what a caller sees, answering as the likeliest reading, so no layer
above learns that a record was ever in doubt.

Two rules follow from holding several. A resume is never advanced locally
while more than one survives, because advancing means reading a tracklist and
which tracklist to read is the question; the resume asks for an
identification instead, since that is the evidence that narrows. And nothing
is written down against a reading that may be wrong, which is what
``settled`` is for.
"""

from __future__ import annotations

from .. import journal
from ..collection.collection import Match, Matches
from ..collection.release import TrackRef
from ..identify.identification import Identification
from ..journal import entries
from ..playback import NowPlayingSnapshot
from .playhead import (
    NowPlaying,
    Playhead,
    QuietWindow,
    ReleasePlayhead,
    ResumeVerdict,
)

# Boundaries an unsettled reading may survive before the likeliest of them is
# taken as right. Two releases sharing several titles would otherwise never
# narrow, and every boundary left in the side would spend an identify call on
# a question nothing is going to answer.
_MAX_UNSETTLED_BOUNDARIES = 3


class SettlingPlayhead(Playhead):
    """The readings still possible, likeliest first, narrowed as they fail.

    Holds one reading in the ordinary case, where it does nothing but
    delegate to it.
    """

    def __init__(self) -> None:
        self._readings: list[ReleasePlayhead] = []
        self._boundaries = 0

    # -- answered as the likeliest reading ------------------------------------

    @property
    def _leading(self) -> ReleasePlayhead | None:
        """The likeliest reading, which is the one a caller is answered with."""
        return self._readings[0] if self._readings else None

    @property
    def now_playing(self) -> NowPlaying | None:
        leading = self._leading
        return leading.now_playing if leading is not None else None

    @property
    def settled(self) -> bool:
        return len(self._readings) <= 1

    def context(self) -> TrackRef | None:
        leading = self._leading
        return leading.context() if leading is not None else None

    def next_context(self) -> TrackRef | None:
        leading = self._leading
        return leading.next_context() if leading is not None else None

    def playhead_ms(self, *, now: float) -> int:
        leading = self._leading
        return leading.playhead_ms(now=now) if leading is not None else 0

    def duration_known(self) -> bool:
        leading = self._leading
        return leading.duration_known() if leading is not None else False

    def current_snapshot(self, *, now: float) -> NowPlayingSnapshot | None:
        leading = self._leading
        return leading.current_snapshot(now=now) if leading is not None else None

    def verified_here(self) -> bool:
        leading = self._leading
        return leading.verified_here() if leading is not None else False

    def mark_verified(self, ref: TrackRef | None) -> None:
        for reading in self._readings:
            reading.mark_verified(ref)

    def reset(self) -> None:
        self._readings = []
        self._boundaries = 0

    # -- where the readings must agree ----------------------------------------

    def at_end_of_side(self, *, now: float) -> bool:
        """Only where every reading has run out of side.

        An end of side declared wrongly turns an inter-track gap into a
        run-out and ends the playback, and the readings disagree about it
        exactly when they put the needle on different sides. Waiting costs a
        late end of side; guessing costs a side cut off mid-play.
        """
        return bool(self._readings) and all(
            reading.at_end_of_side(now=now) for reading in self._readings
        )

    def at_end_of_record(self, *, now: float) -> bool:
        """Only where every reading has run out of record.

        Two readings of one record can be pressed across a different number
        of sides, so agreeing on the end of a side is no agreement about the
        end of the record. What follows a wrong answer is a recommendation
        for a record still playing.
        """
        return bool(self._readings) and all(
            reading.at_end_of_record(now=now) for reading in self._readings
        )

    def near_track_end(self, *, now: float) -> bool:
        """Where any reading has the needle near a track's end.

        This one arms a looser gap rule rather than concluding anything, and
        a gap caught wrongly is held until a resume proves it real. So the
        readings need not agree: a boundary missed is the worse error here,
        because a boundary is what narrows them.
        """
        return any(reading.near_track_end(now=now) for reading in self._readings)

    def advance_on_resume(self, *, now: float) -> ResumeVerdict:
        """Ask for an identification while which tracklist to read is in doubt.

        Advancing locally steps along a tracklist, and which one is the
        question. An identification is the evidence that narrows the
        readings, so an unsettled resume asks for one rather than picking a
        tracklist and stepping along it.
        """
        if not self.settled:
            self._boundaries += 1
            if self._boundaries <= _MAX_UNSETTLED_BOUNDARIES:
                journal.write(
                    entries.PlayheadUnsettled(
                        readings=len(self._readings), boundaries=self._boundaries
                    )
                )
                return ResumeVerdict.REIDENTIFY
            # Nothing has told these readings apart and nothing is going to.
            self._collapse()
        leading = self._leading
        if leading is None:
            return ResumeVerdict.REIDENTIFY
        return leading.advance_on_resume(now=now)

    # -- narrowing -------------------------------------------------------------

    def seed(
        self,
        matches: Matches,
        ident: Identification,
        *,
        now: float,
        quiet: QuietWindow | None = None,
    ) -> None:
        """Take an identification, keeping every reading it could still be.

        A match no surviving reading could have reached is dropped, which is
        what narrows: the record with no such track, or with it somewhere the
        needle could not have got to. When that leaves nothing, the
        identification is about a record none of the readings was following,
        so they start again from it.
        """
        reachable = tuple(match for match in matches if self._reaches(match))
        self._readings = [
            _reading_at(match, ident, now=now, quiet=quiet)
            for match in reachable or matches
        ]
        self._boundaries = 0
        if not self.settled:
            journal.write(
                entries.PlayheadUnsettled(readings=len(self._readings), boundaries=0)
            )

    def _reaches(self, match: Match) -> bool:
        """Whether any reading could have got the needle to ``match``."""
        return any(_reachable(reading, match) for reading in self._readings)

    def _collapse(self) -> None:
        """Take the likeliest reading as right, and stop asking."""
        leading = self._leading
        self._readings = [] if leading is None else [leading]
        journal.write(entries.PlayheadSettled(reason="unnarrowed"))


def _reading_at(
    match: Match, ident: Identification, *, now: float, quiet: QuietWindow | None
) -> ReleasePlayhead:
    """One reading, anchored where the identification puts this match."""
    reading = ReleasePlayhead()
    reading.seed((match,), ident, now=now, quiet=quiet)
    return reading


def _reachable(reading: ReleasePlayhead, match: Match) -> bool:
    """Whether ``match`` is where this reading's needle could have got to.

    The track it is on or the one after it, on the record it is already
    reading. Anywhere else is a different record or a needle that jumped, and
    neither is this reading carrying on.
    """
    playing = reading.now_playing
    if playing is None:
        return True
    if match.release.discogs_id != playing.release.discogs_id:
        return False
    return 0 <= match.track.index - playing.track.index <= 1
