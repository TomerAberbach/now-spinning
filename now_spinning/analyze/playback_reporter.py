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
class StampedTransition:
    transition: TurntableTransition
    now: float
    occurred_at: datetime
    side_ended: bool
    record_ended: bool


class PlaybackReporter:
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
        self._track_open = False
        self._playing = False
        # The playhead is reset before the ending goes out, so what the
        # ending is of is remembered here rather than asked for then.
        self._told: tuple[int, str] | None = None
        self._side_closed: tuple[int, str] | None = None

    def observe(self, transition: TurntableTransition, now: float) -> StampedTransition:
        return StampedTransition(
            transition=transition,
            now=now,
            occurred_at=self._wall_clock(),
            side_ended=self._playhead.at_end_of_side(now=now),
            record_ended=self._playhead.at_end_of_record(now=now),
        )

    async def report(self, transition: TurntableTransition, now: float) -> None:
        await self.emit(self.observe(transition, now), now)

    async def emit(self, observed: StampedTransition, now: float) -> None:
        """``now`` is when the event goes out, which for a held event is
        later than the moment ``observed`` was stamped with."""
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
            # The needle reaches the run-out only by playing off the last
            # track, whatever the playhead says.
            await self._report_track_ended(at, side_ended=True)
        else:
            await self._report_track_ended(at, side_ended=observed.side_ended)
            if self._playing:
                self._playing = False
                await self._report_playback_ended(
                    at, record_ended=observed.record_ended
                )

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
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
        self._side_closed = self._told if side_ended else None
        await self._events.dispatch(TrackEnded(occurred_at=at, side_ended=side_ended))
