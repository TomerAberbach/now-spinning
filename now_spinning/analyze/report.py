"""TurntableState vocabulary in, sink vocabulary out.

A state is how the pipeline models playback. What a sink receives is what
happened to the record, and the two do not line up at the boundaries: the
run-out and a stop both end a track, a stop and the idle that follows it are
one ending rather than two, a stop after the last track ends the side while
the same stop mid-side ends only a track, and a resume onto a track the
playhead already holds is a start and an identification, because a tracklist
determines it as surely as a fingerprint would.

Translating between them takes memory of what the sinks have already been
told (a track that was never reported cannot end), so that much state is kept
here. Nothing else is: whether a transition is worth reporting at all is
decided before it arrives, and what an ending is worth is filled in after it
leaves.

The wall clock is read here too, and only here. Everything upstream times by a
monotonic ``now`` handed in, so the one place a calendar instant is needed is
where an event is addressed to a sink, which keeps a replay's ``occurred_at``
as reproducible as the rest of it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..playback import (
    Ending,
    EventOutlet,
    Lifted,
    PlaybackEnded,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .playhead import Playhead
from .turntable import TurntableState, TurntableTransition


@dataclass(frozen=True)
class Observation:
    """A transition, and what was true about the record when it happened.

    The session moves while an event is withheld. A gap is reported once a
    resume settles it, which is seconds to half a minute later, and by then
    the playhead has advanced across the resume and a record that ended has
    been forgotten. So the calendar instant and the two answers only the
    tracklist can give are read where the transition happened and kept on
    it, rather than being asked for again at the moment it goes out.
    """

    transition: TurntableTransition
    now: float  # the monotonic moment it happened, for a caller timing the hold
    occurred_at: datetime
    side_ended: bool
    record_ended: bool


class PlaybackReporter:
    """What the sinks have been told, and what a transition adds to it."""

    def __init__(
        self,
        events: EventOutlet,
        playhead: Playhead,
        *,
        wall_clock: Callable[[], datetime],
    ):
        self._events = events
        self._playhead = playhead
        self._wall_clock = wall_clock
        # Whether a track and a side are currently open, so an ending is
        # announced once however many states the machine passes through to
        # get there.
        self._track_open = False
        self._playing = False
        # The record and side the sinks were last told about. The playhead
        # is reset before the ending is reported, so what the ending is
        # about is remembered here rather than asked for then.
        self._told: tuple[int, str] | None = None
        # The record and side the track ending last reported closed, or
        # None where it closed no side, which is what tells the playback
        # ending behind it apart from a lift.
        self._side_closed: tuple[int, str] | None = None

    def observe(self, transition: TurntableTransition, now: float) -> Observation:
        """Stamp a transition with what is true about the record right now.

        For a caller that may withhold it: what a sink is told rides on
        answers the session moves past while the event waits.
        """
        return Observation(
            transition=transition,
            now=now,
            occurred_at=self._wall_clock(),
            side_ended=self._playhead.at_end_of_side(now=now),
            record_ended=self._playhead.at_end_of_record(now=now),
        )

    async def report(self, transition: TurntableTransition, now: float) -> None:
        """Report a transition as it happens."""
        await self.emit(self.observe(transition, now), now)

    async def emit(self, observed: Observation, now: float) -> None:
        """Report what a transition means, in the vocabulary the sinks use.

        ``now`` is the moment it is going out, which is the moment a held
        event is let out rather than the one it is stamped with: what the
        sinks are told happened is the stamp, and how far into the track the
        needle has got by the time they hear it is ``now``.
        """
        target = observed.transition.next
        at = observed.occurred_at
        if target is TurntableState.NEEDLE_DOWN:
            self._playing = True
            await self._events.dispatch(PlaybackStarted(occurred_at=at))
        elif target is TurntableState.PLAYING:
            self._track_open = True
            await self._events.dispatch(TrackStarted(occurred_at=at))
            await self._now_playing_at(at, now)
        elif target is TurntableState.SILENCE:
            await self._report_track_ended(at, side_ended=observed.side_ended)
        elif target is TurntableState.RUN_OUT_GROOVE:
            # The run-out groove is the end of the side by definition: it is
            # the one state the needle reaches by playing off the last track.
            await self._report_track_ended(at, side_ended=True)
        else:  # stopped, idle: the needle is off the record
            await self._report_track_ended(at, side_ended=observed.side_ended)
            if self._playing:
                self._playing = False
                await self._report_playback_ended(
                    at, record_ended=observed.record_ended
                )

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
        """Report what is playing, if it has been determined yet.

        Sourced from the playhead, which a local advance seeds as completely
        as an identification does, and ``fingerprint_id`` tells them apart.
        """
        await self._now_playing_at(self._wall_clock(), now, corrects=corrects)

    async def _now_playing_at(
        self, at: datetime, now: float, *, corrects: bool = False
    ) -> None:
        snapshot = self._playhead.current_snapshot(now=now)
        if snapshot is None:
            return
        self._told = (snapshot.release.discogs_id, snapshot.track.side)
        await self._events.dispatch(
            TrackIdentified(occurred_at=at, now_playing=snapshot, corrects=corrects)
        )

    async def _report_playback_ended(self, at: datetime, *, record_ended: bool) -> None:
        """End the playback, saying which ending it was and what it was of.

        A needle lifted mid-side ended no side. A side that ran out ended
        one, and the record's last side ended the record. What each is worth
        beyond that, a fact or a suggestion, is filled in on the way to the
        sinks (see ``notify.endings``): both are reads of the archive, and
        the step must not wait on them.
        """
        closed = self._side_closed
        self._told = None
        self._side_closed = None
        ending: Ending
        if closed is None:
            ending = Lifted()
        elif record_ended:
            ending = RecordEnded(*closed)
        else:
            ending = SideEnded(*closed)
        await self._events.dispatch(PlaybackEnded(occurred_at=at, ending=ending))

    async def _report_track_ended(self, at: datetime, *, side_ended: bool) -> None:
        if not self._track_open:
            return
        self._track_open = False
        # A side ends only through the playhead, and the sinks were told
        # what it held before it could answer.
        self._side_closed = self._told if side_ended else None
        await self._events.dispatch(TrackEnded(occurred_at=at, side_ended=side_ended))
