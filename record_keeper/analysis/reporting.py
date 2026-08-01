"""State vocabulary in, sink vocabulary out.

A state is how the pipeline models playback. What a sink receives is what
happened to the record, and the two do not line up at the boundaries: the
run-out and a stop both end a track, a stop and the idle that follows it are
one ending rather than two, and a resume onto a track the playhead already
holds is a start and an identification, because a tracklist determines it as
surely as a fingerprint would.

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

from collections.abc import Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Self

from ..notify.sinks import EventDispatcher
from ..playback import (
    PlaybackEnded,
    PlaybackStarted,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .tracker import Tracker
from .turntable import State, Transition


class PlaybackReporter:
    """What the sinks have been told, and what a transition adds to it."""

    def __init__(
        self,
        events: EventDispatcher,
        tracker: Tracker,
        *,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._events = events
        self._tracker = tracker
        self._wall_clock = wall_clock
        # Whether a track and a side are currently open, so an ending is
        # announced once however many states the machine passes through to
        # get there.
        self._track_open = False
        self._playing = False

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
        await self._events.__aexit__(exc_type, exc_value, traceback)

    async def report(self, transition: Transition, now: float) -> None:
        """Report what a transition means, in the vocabulary the sinks use."""
        target, at = transition.next, self._wall_clock()
        if target is State.NEEDLE_DOWN:
            self._playing = True
            await self._events.dispatch(PlaybackStarted(occurred_at=at))
        elif target is State.PLAYING:
            self._track_open = True
            await self._events.dispatch(TrackStarted(occurred_at=at))
            await self._now_playing_at(at, now)
        elif target is State.SILENCE:
            await self._report_track_ended(at, side_ended=False)
        elif target is State.RUN_OUT_GROOVE:
            await self._report_track_ended(at, side_ended=True)
        else:  # stopped, idle: the needle is off the record either way
            await self._report_track_ended(at, side_ended=True)
            if self._playing:
                self._playing = False
                await self._events.dispatch(PlaybackEnded(occurred_at=at))

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
        """Report what is playing, if it has been determined yet.

        Sourced from the playhead, which a local advance seeds as completely
        as an identification does, and ``fingerprint_id`` tells them apart.
        """
        await self._now_playing_at(self._wall_clock(), now, corrects=corrects)

    async def _now_playing_at(
        self, at: datetime, now: float, *, corrects: bool = False
    ) -> None:
        snapshot = self._tracker.current_snapshot(now=now)
        if snapshot is None:
            return
        await self._events.dispatch(
            TrackIdentified(occurred_at=at, now_playing=snapshot, corrects=corrects)
        )

    async def _report_track_ended(self, at: datetime, *, side_ended: bool) -> None:
        if not self._track_open:
            return
        self._track_open = False
        await self._events.dispatch(TrackEnded(occurred_at=at, side_ended=side_ended))
