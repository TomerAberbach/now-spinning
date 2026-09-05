"""TurntableState vocabulary in, sink vocabulary out.

A state is how the pipeline models playback. What a sink receives is what
happened to the record, and the two do not line up at the boundaries: the
run-out and a stop both end a track, a stop and the idle that follows it are
one ending rather than two, a stop after the last track ends the side while
the same stop mid-side ends only a track, and a resume onto a track the
playhead already holds is a start and an identification, because a tracklist
determines it as surely as a fingerprint would.

Translating between them takes memory of what the sinks have already been
told — a track that was never reported cannot end — so that much state lives
here. Nothing else does: whether a transition is worth reporting at all is
decided before it arrives.

The wall clock lives here too, and only here. Everything upstream times by a
monotonic ``now`` handed in, so the one place a calendar instant is wanted is
where an event is addressed to a sink — which keeps a replay's ``occurred_at``
as reproducible as the rest of it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

from ..notify.facts import FactFinder
from ..notify.recommend import Recommender
from ..notify.sinks import EventDispatcher
from ..playback import (
    Ending,
    Fact,
    Lifted,
    PlaybackEnded,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    Suggested,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .playhead import Playhead
from .turntable import TurntableState, TurntableTransition


class PlaybackReporter:
    """What the sinks have been told, and what a transition adds to it."""

    def __init__(
        self,
        events: EventDispatcher,
        playhead: Playhead,
        *,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        recommender: Recommender | None = None,
        fact_finder: FactFinder | None = None,
    ):
        self._events = events
        self._playhead = playhead
        self._wall_clock = wall_clock
        self._recommender = recommender
        self._fact_finder = fact_finder
        # Whether a track and a side are currently open, so an ending is
        # announced once however many states the machine passes through to
        # get there.
        self._track_open = False
        self._playing = False
        # Whether the track ending last reported was the side's end, which is
        # what tells the playback ending behind it apart from a lift.
        self._side_ended_last = False
        # The record and side the sinks were last told about. The playhead
        # is reset before the ending is reported, so what a suggestion and a
        # fact are measured against are remembered here rather than asked
        # for then.
        self._release_id: int | None = None
        self._side = ""
        # The playback ending still being asked about. A side ending is
        # worth a fact and a record ending a suggestion too, and each is a
        # read of the archive off the loop that the step would otherwise
        # wait out. So the asking runs on a task, and whatever is reported
        # next waits for it first, so the sinks still hear the ending
        # before what follows it.
        self._ending: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        """Open the sinks, ready to be told things."""
        await self._events.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close them, and finish what they had in flight."""
        await self._settle_ending()
        await self._events.__aexit__(exc_type, exc_value, traceback)

    async def report(
        self,
        transition: TurntableTransition,
        now: float,
        *,
        side_ended: bool | None = None,
        record_ended: bool | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        """Report what a transition means, in the vocabulary the sinks use.

        Every keyword argument is for a caller that held the answer back,
        because the session moves while it waits. ``side_ended`` is what the
        playhead said when the track ended, which it has moved on from by
        the time the gap is reported. ``record_ended`` is the same answer
        about the record, which the caller reads before it forgets what was
        playing. ``occurred_at`` is when the transition happened, which is
        what a sink builds a timeline from: a gap held until a resume proves
        it real was measured up to half a minute before it goes out. Left
        out, each is read here, which is right for a transition reported as
        it happens.
        """
        await self._settle_ending()
        target = transition.next
        at = occurred_at or self._wall_clock()
        if target is TurntableState.NEEDLE_DOWN:
            self._playing = True
            await self._events.dispatch(PlaybackStarted(occurred_at=at))
        elif target is TurntableState.PLAYING:
            self._track_open = True
            await self._events.dispatch(TrackStarted(occurred_at=at))
            await self._now_playing_at(at, now)
        elif target is TurntableState.SILENCE:
            await self._report_track_ended(
                at, side_ended=self._ended_side(side_ended, now)
            )
        elif target is TurntableState.RUN_OUT_GROOVE:
            # The run-out groove is the end of the side by definition: it is
            # the one state the needle reaches by playing off the last track.
            await self._report_track_ended(at, side_ended=True)
        else:  # stopped, idle: the needle is off the record
            await self._report_track_ended(
                at, side_ended=self._ended_side(side_ended, now)
            )
            if self._playing:
                self._playing = False
                await self._report_playback_ended(
                    at, record_ended=self._ended_record(record_ended, now)
                )

    def now_wall(self) -> datetime:
        """The calendar instant now, for a caller about to hold something back.

        The wall clock lives here, so a caller that must stamp a moment it
        will report later asks for it rather than reaching for a clock of
        its own.
        """
        return self._wall_clock()

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
        """Report what is playing, if it has been determined yet.

        Sourced from the playhead, which a local advance seeds as completely
        as an identification does, and ``fingerprint_id`` tells them apart.
        """
        await self._settle_ending()
        await self._now_playing_at(self._wall_clock(), now, corrects=corrects)

    async def _now_playing_at(
        self, at: datetime, now: float, *, corrects: bool = False
    ) -> None:
        snapshot = self._playhead.current_snapshot(now=now)
        if snapshot is None:
            return
        self._release_id = snapshot.discogs_release_id
        self._side = snapshot.side
        await self._events.dispatch(
            TrackIdentified(occurred_at=at, now_playing=snapshot, corrects=corrects)
        )

    def _ended_side(self, held: bool | None, now: float) -> bool:
        """What a caller held back, or the playhead where nothing did."""
        return self._side_ended(now) if held is None else held

    def _ended_record(self, held: bool | None, now: float) -> bool:
        """The same, for whether the record itself is over.

        A caller that forgets the record before it reports the ending has to
        answer this before it forgets, because the playhead reset that
        follows leaves nothing to ask.
        """
        if held is not None:
            return held
        return self._playhead.at_end_of_record(now=now)

    def _side_ended(self, now: float) -> bool:
        """Whether the track that just ended was the side's last, played out.

        Lifting the needle ends a track wherever it sits, and only the
        tracklist tells a lift mid-side from the same lift after the last
        track. So the playhead answers this, and answers no for a record
        nothing identified — which is also the record whose run-out goes
        undetected, so the two stay consistent.

        Taken as the track ends rather than when a run-out later confirms it,
        because a gap that turns out to be the end of the side is still the
        end of the side, and the events go out in that order. A caller that
        holds a gap back must answer it at that moment and hand the answer
        in, since the playhead has moved by the time the gap is reported.
        """
        return self._playhead.at_end_of_side(now=now)

    async def _report_playback_ended(self, at: datetime, *, record_ended: bool) -> None:
        """End the playback, asking what to put on next and what to say.

        Both questions are asked here rather than by a sink because the
        answers belong to every sink, and a sink cannot produce an event for
        the others. Asking costs a file read on a thread, and the ending
        goes out once it is answered, on a task, so the step is not held up
        while nothing is playing and the loop stays on the audio's cadence.

        Which ending this is decides what is asked. A needle lifted mid-side
        ended no side, so nothing is asked: a fact is for a listener holding
        the record. A side that will be flipped is worth a fact, because the
        side ahead is most of what there is to say. Only a finished record is
        worth a suggestion, since a side A about to be flipped is not a
        record finishing.
        """
        release_id, side = self._release_id, self._side
        side_ended = self._side_ended_last
        self._release_id = None
        self._side = ""
        self._side_ended_last = False
        if not record_ended and not side_ended:
            await self._events.dispatch(PlaybackEnded(occurred_at=at, ending=Lifted()))
            return
        self._ending = asyncio.create_task(
            self._end_playback(at, release_id, side, record_ended=record_ended)
        )

    async def _end_playback(
        self, at: datetime, release_id: int | None, side: str, *, record_ended: bool
    ) -> None:
        fact = await self._fact(release_id, side, at)
        ending: Ending = (
            RecordEnded(fact=fact, play_next=await self._suggestion(release_id, at))
            if record_ended
            else SideEnded(fact=fact)
        )
        await self._events.dispatch(PlaybackEnded(occurred_at=at, ending=ending))

    async def _settle_ending(self) -> None:
        """Wait for the ending still being asked about to go out."""
        ending, self._ending = self._ending, None
        if ending is not None:
            await ending

    async def _fact(
        self, release_id: int | None, side: str, at: datetime
    ) -> Fact | None:
        if self._fact_finder is None:
            return None
        return await self._fact_finder.find(release_id, side, at)

    async def _suggestion(
        self, release_id: int | None, at: datetime
    ) -> Suggested | None:
        if self._recommender is None:
            return None
        return await self._recommender.suggest(release_id, at)

    async def _report_track_ended(self, at: datetime, *, side_ended: bool) -> None:
        if not self._track_open:
            return
        self._track_open = False
        self._side_ended_last = side_ended
        await self._events.dispatch(TrackEnded(occurred_at=at, side_ended=side_ended))
