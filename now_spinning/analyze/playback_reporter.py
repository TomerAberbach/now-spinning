from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..playback import (
    Ending,
    EventOutlet,
    IdentifiedAs,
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
        self._unowned: list[_Unowned] = []
        self._track_ended_at = -math.inf
        self._playback_started_at: datetime | None = None
        self._told: _Told | None = None
        # Set where the track ends, so the playback's ending agrees with the
        # track's. The playhead is reset before the playback's goes out.
        self._ending: Ending = Lifted()

    async def report(self, transition: TurntableTransition, now: float) -> None:
        await self.emit(self.stamp(transition, now))

    async def emit(self, stamped: StampedTransition) -> None:
        to_state = stamped.transition.to_state
        occurred_at = stamped.occurred_at
        if to_state is TurntableState.NEEDLE_DOWN:
            await self._begin_playback(occurred_at)
        elif to_state is TurntableState.PLAYING:
            self._track_open = True
            # A held gap goes out after the next track may have been identified.
            self._unowned = [
                unowned
                for unowned in self._unowned
                if unowned.captured_at > self._track_ended_at
            ]
            await self._event_outlet.dispatch(
                TrackStarted(
                    occurred_at=occurred_at, music_played_s=stamped.music_played_s
                )
            )
            await self._now_playing_at(occurred_at, stamped.now)
        else:
            await self._report_track_ended(stamped)
            if to_state not in (TurntableState.SILENCE, TurntableState.RUN_OUT):
                await self._end_playback(occurred_at)

    async def begin_after_run_out(self) -> None:
        """Music after a settled run-out is another playback, though the
        needle never left the record."""
        occurred_at = self._wall_clock()
        await self._end_playback(occurred_at)
        await self._begin_playback(occurred_at)

    async def _begin_playback(self, occurred_at: datetime) -> None:
        self._playback_started_at = occurred_at
        self._told = None
        self._ending = Lifted()
        await self._event_outlet.dispatch(PlaybackStarted(occurred_at=occurred_at))

    async def _end_playback(self, occurred_at: datetime) -> None:
        started_at, self._playback_started_at = self._playback_started_at, None
        if started_at is None:
            return
        await self._event_outlet.dispatch(
            PlaybackEnded(
                occurred_at=occurred_at, ending=self._ending, started_at=started_at
            )
        )

    async def _report_track_ended(self, stamped: StampedTransition) -> None:
        if not self._track_open:
            return
        self._track_open = False
        self._track_ended_at = stamped.now
        self._ending = self._ending_of(stamped)
        await self._event_outlet.dispatch(
            TrackEnded(
                occurred_at=stamped.occurred_at,
                side_ended=stamped.side_ended,
                record_ended=stamped.record_ended,
                identified_as=self._identified_as(by=stamped.now),
            )
        )

    def _ending_of(self, stamped: StampedTransition) -> Ending:
        told = self._told
        if told is None or not stamped.side_ended:
            return Lifted()
        ended = RecordEnded if stamped.record_ended else SideEnded
        return ended(told.release, told.side, settled=told.settled)

    def stamp(self, transition: TurntableTransition, now: float) -> StampedTransition:
        # The needle reaches the run-out only by playing off the last track,
        # whatever the playhead says.
        side_ended = (
            transition.to_state is TurntableState.RUN_OUT
            or self._playhead.at_end_of_side(now=now)
        )
        return StampedTransition(
            transition=transition,
            now=now,
            occurred_at=self._wall_clock(),
            side_ended=side_ended,
            record_ended=side_ended and self._playhead.on_last_side(),
        )

    def _identified_as(self, *, by: float) -> IdentifiedAs | None:
        return next(
            (
                unowned.identified_as
                for unowned in reversed(self._unowned)
                if unowned.captured_at <= by
            ),
            None,
        )

    def not_in_collection(
        self, identified_as: IdentifiedAs, *, captured_at: float
    ) -> None:
        """Goes out with the end of the track playing at ``captured_at``, unless
        a release in the collection is identified before then."""
        self._unowned.append(_Unowned(identified_as, captured_at))

    async def report_now_playing(self, now: float, *, corrects: bool = False) -> None:
        await self._now_playing_at(self._wall_clock(), now, corrects=corrects)

    async def _now_playing_at(
        self, occurred_at: datetime, now: float, *, corrects: bool = False
    ) -> None:
        snapshot = self._playhead.current_snapshot(now=now)
        if snapshot is None:
            return
        self._unowned.clear()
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
class _Unowned:
    identified_as: IdentifiedAs
    captured_at: float
    """On the time base: the end of the clip it was identified from."""


@dataclass(frozen=True)
class _Told:
    release: ReleaseInfo
    side: str
    settled: bool
