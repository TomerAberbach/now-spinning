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
    ReleaseInfo,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from .playhead import Playhead
from .turntable import IntoPlaying, TurntableState, TurntableTransition


@dataclass(frozen=True)
class StampedTransition:
    transition: TurntableTransition
    now: float
    """The time-base moment the transition happened, and what the playhead is read at
    when the event goes out, however much later that is: a sink dates the track's start
    from the offset and occurred_at together, and the two must be of one moment."""
    occurred_at: datetime
    side_ended: bool
    record_ended: bool

    @property
    def music_played_s(self) -> float:
        if not isinstance(self.transition, IntoPlaying):
            return 0.0
        return max(0.0, self.now - self.transition.music_since)


class PlaybackReporter:
    def __init__(
        self,
        event_outlet: EventOutlet,
        playhead: Playhead,
        *,
        wall_clock: Callable[[], datetime],
    ):
        self._event_outlet = event_outlet
        self._playhead = playhead
        self._wall_clock = wall_clock
        self._track_open = False
        self._playback_started_at: datetime | None = None
        # The playhead is reset before the ending goes out, so what the
        # ending is of is remembered here rather than asked for then.
        self._told: _Told | None = None
        self._side_closed: _Told | None = None

    async def report(self, transition: TurntableTransition, now: float) -> None:
        await self.emit(self.stamp(transition, now))

    async def emit(self, stamped: StampedTransition) -> None:
        to_state = stamped.transition.to_state
        occurred_at = stamped.occurred_at
        if to_state is TurntableState.NEEDLE_DOWN:
            await self._begin_playback(occurred_at)
        elif to_state is TurntableState.PLAYING:
            self._track_open = True
            await self._event_outlet.dispatch(
                TrackStarted(
                    occurred_at=occurred_at, music_played_s=stamped.music_played_s
                )
            )
            await self._now_playing_at(occurred_at, stamped.now)
        elif to_state is TurntableState.SILENCE:
            await self._report_track_ended(occurred_at, side_ended=stamped.side_ended)
        elif to_state is TurntableState.RUN_OUT:
            # The needle reaches the run-out only by playing off the last
            # track, whatever the playhead says.
            await self._report_track_ended(occurred_at, side_ended=True)
        else:
            await self._report_track_ended(occurred_at, side_ended=stamped.side_ended)
            await self._end_playback(occurred_at, record_ended=stamped.record_ended)

    async def begin_after_run_out(self, run_out: StampedTransition) -> None:
        """Music after a settled run-out is another playback, though the
        needle never left the record. The run-out ended the track, and whether
        it ended the record is read where the needle reached it."""
        occurred_at = self._wall_clock()
        await self._end_playback(occurred_at, record_ended=run_out.record_ended)
        await self._begin_playback(occurred_at)

    async def _begin_playback(self, occurred_at: datetime) -> None:
        self._playback_started_at = occurred_at
        self._told = None
        self._side_closed = None
        await self._event_outlet.dispatch(PlaybackStarted(occurred_at=occurred_at))

    async def _end_playback(self, occurred_at: datetime, *, record_ended: bool) -> None:
        started_at, self._playback_started_at = self._playback_started_at, None
        if started_at is None:
            return
        await self._report_playback_ended(
            occurred_at, started_at=started_at, record_ended=record_ended
        )

    async def _report_track_ended(
        self, occurred_at: datetime, *, side_ended: bool
    ) -> None:
        if not self._track_open:
            return
        self._track_open = False
        self._side_closed = self._told if side_ended else None
        await self._event_outlet.dispatch(
            TrackEnded(occurred_at=occurred_at, side_ended=side_ended)
        )

    async def _report_playback_ended(
        self, occurred_at: datetime, *, started_at: datetime, record_ended: bool
    ) -> None:
        closed = self._side_closed
        ending: Ending
        if closed is None:
            ending = Lifted()
        elif record_ended:
            ending = RecordEnded(closed.release, closed.side, settled=closed.settled)
        else:
            ending = SideEnded(closed.release, closed.side, settled=closed.settled)
        await self._event_outlet.dispatch(
            PlaybackEnded(occurred_at=occurred_at, ending=ending, started_at=started_at)
        )

    def stamp(self, transition: TurntableTransition, now: float) -> StampedTransition:
        return StampedTransition(
            transition=transition,
            now=now,
            occurred_at=self._wall_clock(),
            side_ended=self._playhead.at_end_of_side(now=now),
            record_ended=self._playhead.at_end_of_record(now=now),
        )

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
        await self._now_playing_at(self._wall_clock(), now, corrects=corrects)

    async def _now_playing_at(
        self, occurred_at: datetime, now: float, *, corrects: bool = False
    ) -> None:
        snapshot = self._playhead.current_snapshot(now=now)
        if snapshot is None:
            return
        self._told = _Told(snapshot.release, snapshot.track.side, snapshot.settled)
        await self._event_outlet.dispatch(
            TrackIdentified(
                occurred_at=occurred_at,
                now_playing=snapshot,
                corrects=corrects,
                earlier_on_side=self._playhead.earlier_on_side(),
            )
        )


@dataclass(frozen=True)
class _Told:
    release: ReleaseInfo
    side: str
    settled: bool
