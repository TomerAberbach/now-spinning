from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from itertools import takewhile
from typing import Generic, TypeVar

from ... import journal
from ...config import EinkConfig
from ...control import (
    PanelPicture,
    QueueReply,
    ScreenControl,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from ...idle_slot import IdleSlot
from ...journal import entries
from ...live_state import PanelStatus
from ...playback import PlaybackEnded, PlaybackEvent
from ...thread import to_thread
from ..sinks import STOP_DEADLINE_S, EventSink
from .draw.typeset import shaping_available
from .idle import IdleScreens, UndrawableScreen
from .panel import Panel, open_panel
from .render import Frame, FrameRenderer
from .schedule import (
    Awake,
    FullRefresh,
    IdleJob,
    PaintJob,
    PanelState,
    PanelTimer,
    PartialRefresh,
    RefreshPolicy,
    SkippedRefresh,
    SleepJob,
    bar_advancing,
)
from .screen import (
    BlankScreen,
    CardScreen,
    Drawable,
    HeldScreen,
    IdleDrawable,
    IdleScreen,
    LastTrackLine,
    Screen,
    StatusScreen,
    is_idle,
    last_played_after,
    screen_for,
)

D = TypeVar("D", bound=Drawable, covariant=True)


class EinkSink(EventSink, ScreenControl):
    def __init__(
        self,
        config: EinkConfig,
        *,
        panel: Panel | None = None,
        policy: RefreshPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        idle_screens: IdleScreens | None = None,
        show_status: Callable[[PanelStatus], None] = lambda _: None,
    ):
        """``idle_screens``'s wall clock places the night as well as the
        screens' days. ``show_status`` is told what the panel is doing as it
        may have changed."""
        self._config = config
        self._policy = policy or RefreshPolicy(
            min_progress_refresh_s=config.min_progress_refresh_s
        )
        self._clock = clock
        self._panel = panel
        self._renderer: FrameRenderer | None = None
        self._queue: deque[Screen] = deque()
        self._state = PanelState(power=Awake(self._clock()))
        self._last_played: LastTrackLine | None = None
        self._idle_screens = idle_screens or IdleScreens()
        self._between_records = True
        """Whether the last playback event ended a playback, or none has
        arrived. A side that ran out is still playing until its playback
        ends."""
        self._move_wanted = False
        """Whether a screen was queued since the worker last saw that the rotation
        has a move due to show it."""
        self._screen_requests: list[_ScreenRequest] = []
        """Answered by the worker, so a request paints between its other jobs."""
        self._queued_slot: IdleSlot | None = None
        """What the rotation shows next, ahead of its own order. Kept apart from the
        panel's state, which a paint under way replaces when it ends."""
        self._undrawable: set[IdleSlot] = set()
        """The slots whose screen failed the last time it was built or rendered."""
        self._show_status = show_status
        self._painting: str | None = None
        """What a full refresh under way paints."""
        self._painted_at: datetime | None = None
        """On the wall clock, of the last full refresh."""
        self._painted_frame: Frame | None = None
        self._picture_of: tuple[Frame, PanelPicture] | None = None
        """Kept, so a frame is encoded once however often its picture is asked
        for."""
        self._encoding = asyncio.Lock()
        self._move: _Move | None = None
        """The rotation's next move. Kept, because working its wall clock out again at
        each status would make every status differ."""
        self._wake = asyncio.Event()
        self._stopping = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None

    @property
    def showing(self) -> Drawable | None:
        return self._state.showing

    async def start(self) -> None:
        if self._worker is not None:
            return
        if self._panel is None:
            panel = await to_thread(open_panel, self._config)
            if panel is None:
                raise PanelUnavailable(
                    f"no e-ink panel could be opened with driver {self._config.driver}"
                )
            self._panel = panel
        if not shaping_available():
            journal.write(entries.EinkUnshapedText())
        self._stopping.clear()
        self._state = replace(self._state, power=Awake(self._clock()))
        if self._idle_screens.rotates:
            # So a restart between records leaves the panel showing something.
            self._state = self._state.rotating_at(self._clock())
        self._worker = asyncio.create_task(self._run(), name="eink-panel")
        self._publish()

    async def _run(self) -> None:
        """Waits only after a turn with nothing to do. The wake is cleared
        before the turn, so work that arrives during it is not slept through."""
        while not self._stopping.is_set():
            self._wake.clear()
            if await self.step():
                continue
            try:
                async with asyncio.timeout(self._wake_interval()):
                    await self._wake.wait()
            except TimeoutError:
                pass

    def _wake_interval(self) -> float | None:
        now = self._clock()
        timers = self._state.timers(now, policy=self._policy)
        if not timers:
            return None
        return max(0.0, min(timer.at for timer in timers) - now)

    async def step(self) -> bool:
        """One job: an event, the screen requests one move answers, a move for
        a queued screen, or a due timer. False where there was none."""
        try:
            return await self._turn()
        finally:
            self._publish()

    async def _turn(self) -> bool:
        now = self._clock()
        if (screen := self._next_queued()) is not None:
            self._state = self._state.arrived(screen, now)
            match screen:
                case HeldScreen():
                    await self._hold(screen.fallback_screen)
                case IdleScreen():
                    # A standing screen moves on to the rotation by its timer.
                    if not self._state.standing(now, self._policy):
                        await self._paint_idle(cause="event")
                case _:
                    await self._paint(screen, cause="event")
            return True
        if self._screen_requests:
            await self._answer_screen_requests()
            return True
        if self._move_wanted:
            self._move_wanted = False
            self._ensure_move(now)
            return True
        if (timer := self._due(now)) is not None:
            await self._do(timer.job)
            return True
        return False

    def _ensure_move(self, now: float) -> None:
        """A blank panel has no move of the rotation's due, so a screen queued
        on one brings its own."""
        timers = self._state.timers(now, policy=self._policy)
        if self._between_records and not any(
            isinstance(timer.job, IdleJob) for timer in timers
        ):
            self._state = self._state.rotating_at(now)

    def _publish(self) -> None:
        state = self._state
        self._show_status(
            PanelStatus(
                showing=None if state.showing is None else _screen_name(state.showing),
                painted_at=self._painted_at,
                painting=self._painting,
                failed=state.failing,
                queued=self._queued_slot,
                next_slot=(
                    state.first_slot(self._policy)
                    if self._idle_screens.rotates
                    else None
                ),
                moves_at=self._moves_at(),
            )
        )

    def _moves_at(self) -> datetime | None:
        now = self._clock()
        due = next(
            (
                timer.at
                for timer in self._state.timers(now, policy=self._policy)
                if isinstance(timer.job, IdleJob)
            ),
            None,
        )
        if due is None:
            self._move = None
        elif self._move is None or self._move.due != due:
            at = self._idle_screens.now() + timedelta(seconds=round(due - now))
            self._move = _Move(due, at)
        return None if self._move is None else self._move.at

    async def next_screen(self) -> ScreenReply:
        return await self._requested(None)

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        return await self._requested(slot)

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        if not self._running:
            return _NOT_RUNNING
        if not self._idle_screens.rotates:
            return _HISTORY_OFF
        replaced = None if self._queued_slot is slot else self._queued_slot
        self._queued_slot = slot
        journal.write(entries.EinkQueued(slot=slot, replaced=replaced))
        self._move_wanted = True
        self._wake.set()
        self._publish()
        return ScreenQueued(slot, replaced)

    def unqueue_screen(self) -> QueueReply:
        slot, self._queued_slot = self._queued_slot, None
        if slot is not None:
            _unqueued(slot, reason="canceled")
            self._publish()
        return ScreenUnqueued(slot)

    async def picture(self) -> PanelPicture:
        async with self._encoding:
            frame = self._painted_frame
            if frame is None:
                return PanelPicture(None)
            if self._picture_of is None or self._picture_of[0] is not frame:
                self._picture_of = (frame, PanelPicture(await to_thread(frame.png)))
            return self._picture_of[1]

    async def _requested(self, slot: IdleSlot | None) -> ScreenReply:
        if not self._running:
            return _NOT_RUNNING
        request = _ScreenRequest(slot, asyncio.get_running_loop().create_future())
        self._screen_requests.append(request)
        self._wake.set()
        return await request.reply

    @property
    def _running(self) -> bool:
        worker = self._worker
        return (
            self._panel is not None
            and not self._stopping.is_set()
            and (worker is None or not worker.done())
        )

    async def _answer_screen_requests(self) -> None:
        """One move answers the first request waiting and those right after it
        that ask for the same, so the panel ends on the last one asked for.
        Each stays listed until answered, so a stop that cancels the move still
        answers it."""
        slot = self._screen_requests[0].slot
        requests = list(takewhile(lambda r: r.slot is slot, self._screen_requests))
        reply = await self._shown(slot)
        for request in requests:
            self._screen_requests.remove(request)
            if not request.reply.done():
                request.reply.set_result(reply)

    async def _shown(self, slot: IdleSlot | None) -> ScreenReply:
        if not self._between_records:
            return ScreenRefused("a record is playing")
        if not self._idle_screens.rotates:
            return _HISTORY_OFF
        painted = await self._paint_idle(cause="request", slot=slot)
        if painted is _Unpainted.FAILED:
            return ScreenRefused("the screen failed to paint; the journal says why")
        if painted is _Unpainted.NOTHING:
            subject = "idle rotation" if slot is None else f"{slot} screen"
            return ScreenRefused(f"the {subject} has nothing to show")
        return ScreenShown(_screen_name(painted))

    def _next_queued(self) -> Screen | None:
        screen = self._queue.popleft() if self._queue else None
        while (
            screen is not None and self._queue and _supersedes(self._queue[0], screen)
        ):
            screen = self._queue.popleft()
        return screen

    async def _hold(self, fallback_screen: StatusScreen | None) -> None:
        if fallback_screen is None:
            return
        if (completed_card_screen := self._state.bar_completion()) is not None:
            await self._paint(completed_card_screen, cause="bar_completed")
        self._state = self._state.holding(fallback_screen, self._clock())

    def _due(self, now: float) -> PanelTimer | None:
        return self._state.due(now, policy=self._policy)

    async def _do(self, job: PaintJob | SleepJob | IdleJob) -> None:
        if isinstance(job, SleepJob):
            await self._sleep_panel()
            journal.write(entries.EinkSlept())
            return
        if isinstance(job, IdleJob):
            await self._rotate()
            return
        if job.ticks:
            self._state = self._state.ticked(self._clock())
        await self._paint(job.screen, cause=job.cause, force=job.force)

    async def _sleep_panel(self) -> None:
        try:
            await to_thread(self._opened_panel.sleep)
        except Exception as error:
            # Asleep regardless, as a Waveshare sleep that raised is: a sleep
            # retried every turn would keep the worker spinning.
            journal.write(entries.EinkPanelFailed.of(error, action="sleep"))
        self._state = self._state.after_sleep()

    async def _rotate(self) -> None:
        """The rotation's timed move, which waits out the night rather than
        wake the panel to replace a screen."""
        night = self._idle_screens.night_left(
            start_hour=self._config.night_start_hour,
            end_hour=self._config.night_end_hour,
        )
        if night is None or isinstance(self.showing, BlankScreen | None):
            await self._paint_idle(cause="idle")
            return
        resumes_at = self._clock() + night.total_seconds()
        self._state = self._state.idle_resuming_at(resumes_at)
        journal.write(entries.EinkNight(resumes_in_s=round(night.total_seconds())))

    async def _paint_idle(
        self, *, cause: str, slot: IdleSlot | None = None
    ) -> IdleDrawable | _Unpainted:
        """The idle screen painted, or why none was: ``slot``'s, or with None
        the rotation's next."""
        queued: _Drawn[IdleDrawable] | None = None
        passed_over: set[IdleSlot] = set()
        try:
            if slot is not None:
                drawn = await self._draw_slot(slot)
            else:
                queued = await self._draw_queued()
                drawn = queued or await self._draw_next(passed_over)
        except UndrawableScreen as error:
            self._pass_over(error)
            return _Unpainted.FAILED
        except Exception as error:
            self._failed(error)
            return _Unpainted.FAILED
        if drawn is None:
            return _Unpainted.NOTHING
        screen = drawn.screen
        if isinstance(screen, BlankScreen) and isinstance(
            self.showing, BlankScreen | None
        ):
            # Nothing to show and nothing shown: a blank would only flash.
            self._state = self._state.rotating_at(None)
        # Forced, so the rotation's time restarts even where the screen is the
        # one it replaces.
        elif not await self._paint_drawn(drawn, cause=cause, force=True):
            if queued is not None:
                _unqueued(queued.screen.slot, reason="failed")
            return _Unpainted.FAILED
        if is_idle(screen):
            return screen
        if not passed_over:
            return _Unpainted.NOTHING
        # A blank has no move due, and a screen that failed may draw later.
        self._state = self._state.rotating_at(
            self._clock() + self._policy.idle_interval_s
        )
        return _Unpainted.FAILED

    async def _draw_slot(self, slot: IdleSlot) -> _Drawn[IdleDrawable] | None:
        screen = await self._idle_screens.screen_of(slot)
        return None if screen is None else await self._draw_idle(screen)

    async def _draw_next(self, passed_over: set[IdleSlot]) -> _Drawn[Drawable]:
        """The rotation's next screen. A slot whose screen cannot be drawn is
        added to ``passed_over`` and never tried again, so this ends."""
        first = self._state.first_slot(self._policy)
        while True:
            try:
                screen = await self._idle_screens.next_screen(
                    self.showing, first, without=passed_over
                )
                if is_idle(screen):
                    return await self._draw_idle(screen)
                return await self._draw(screen)
            except UndrawableScreen as error:
                self._pass_over(error)
                passed_over.add(error.slot)

    async def _draw_queued(self) -> _Drawn[IdleDrawable] | None:
        """The queued slot's screen, taken off the queue. One that cannot be
        drawn is dropped, so it never stands between the rotation and its
        next."""
        while (slot := self._queued_slot) is not None:
            try:
                drawn = await self._draw_slot(slot)
            except UndrawableScreen as error:
                self._pass_over(error)
                drawn, reason = None, "failed"
            else:
                reason = "nothing_to_show"
            if self._queued_slot is not slot:
                # Replaced or dropped while it was built.
                continue
            self._queued_slot = None
            if drawn is not None:
                return drawn
            _unqueued(slot, reason=reason)
        return None

    async def _draw_idle(self, screen: IdleDrawable) -> _Drawn[IdleDrawable]:
        slot = screen.slot
        try:
            drawn = await self._draw(screen)
        except Exception as error:
            raise UndrawableScreen(slot, error) from error
        self._undrawable.discard(slot)
        return drawn

    def _pass_over(self, undrawable: UndrawableScreen) -> None:
        slot = undrawable.slot
        if slot not in self._undrawable:
            journal.write(entries.EinkRenderFailed.of(undrawable.error, slot=slot))
        self._undrawable.add(slot)

    async def _paint(
        self, screen: Drawable, *, cause: str, force: bool = False
    ) -> bool:
        """False where the paint failed."""
        try:
            drawn = await self._draw(screen)
        except Exception as error:
            self._failed(error)
            return False
        return await self._paint_drawn(drawn, cause=cause, force=force)

    async def _draw(self, screen: D) -> _Drawn[D]:
        return _Drawn(screen, await to_thread(self._frame_renderer.frame, screen))

    async def _paint_drawn(
        self, drawn: _Drawn[Drawable], *, cause: str, force: bool
    ) -> bool:
        screen, frame = drawn.screen, drawn.frame
        try:
            state = self._state
            refresh = state.refresh_for(
                screen,
                self._clock(),
                force=force,
                bar_px=self._frame_renderer.bar_px,
                policy=self._policy,
            )
            if isinstance(refresh, SkippedRefresh):
                self._state = state.after_skip()
                return True
            woke = state.asleep
            if isinstance(refresh, FullRefresh) or frame.strip is None:
                self._painting = _screen_name(screen)
                self._publish()
            in_part = await self._drive(screen, frame, refresh)
            self._painted_frame = frame
            at = self._clock()
            self._state = state = state.after_paint(screen, at, in_part=in_part)
            if not in_part:
                self._painted_at = self._idle_screens.now()
            self._record(screen, state, at, in_part=in_part, woke=woke, cause=cause)
        except Exception as error:
            self._failed(error)
            return False
        finally:
            self._painting = None
        return True

    def _failed(self, error: Exception) -> None:
        # Once per streak of failures: a panel that stays broken is retried at
        # a bounded rate, and the first failure says why.
        if not self._state.failing:
            journal.write(entries.EinkRenderFailed.of(error))
        self._state = self._state.after_failure(self._clock())

    @property
    def _frame_renderer(self) -> FrameRenderer:
        if self._renderer is None:
            self._renderer = FrameRenderer(
                self._opened_panel.width, self._opened_panel.height, config=self._config
            )
        return self._renderer

    async def _drive(
        self, screen: Drawable, frame: Frame, refresh: PartialRefresh | FullRefresh
    ) -> bool:
        if isinstance(refresh, PartialRefresh) and frame.strip is not None:
            return await to_thread(
                self._opened_panel.paint_partial, frame.image, frame.strip
            )
        grows = bar_advancing(policy=self._policy, showing=screen, painted=screen)
        await to_thread(self._opened_panel.paint_full, frame.image, grows=grows)
        return False

    @property
    def _opened_panel(self) -> Panel:
        if self._panel is None:
            raise RuntimeError("the panel is not open")
        return self._panel

    def _record(
        self,
        screen: Drawable,
        state: PanelState,
        at: float,
        *,
        in_part: bool,
        woke: bool,
        cause: str,
    ) -> None:
        journal.write(
            entries.EinkPainted(
                screen=_screen_name(screen),
                refresh="partial" if in_part else "full",
                woke=woke,
                cause=cause,
            )
        )
        if (until := state.standing_until(self._policy)) is not None:
            journal.write(
                entries.EinkStanding(
                    screen=_screen_name(screen), standing_s=round(until - at, 3)
                )
            )

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        try:
            async with asyncio.timeout(deadline_s):
                await self._close()
        except TimeoutError:
            # The refresh under way is cancelled, still running on its thread,
            # so the panel is left as it was and keeps whatever that paints.
            journal.write(entries.EinkCloseSkipped(waited_s=deadline_s))

    async def _close(self) -> None:
        if (worker := self._worker) is not None:
            self._worker = None
            # Asked to finish, and cancelled only at the deadline: a refresh
            # under way is seconds of SPI, and cancelling the await leaves it
            # writing while the closing blank drives the same bus.
            self._stopping.set()
            self._wake.set()
            try:
                await worker
            except Exception:
                pass  # the worker died on its own, and the bus is free
        for request in self._screen_requests:
            if not request.reply.done():
                request.reply.set_result(ScreenRefused("the panel is stopping"))
        self._screen_requests = []
        await self._idle_screens.aclose()
        if self._panel is not None:
            if self.showing is not None and not isinstance(self.showing, BlankScreen):
                await self._paint(BlankScreen(), cause="stop", force=True)
            await self._sleep_panel()

    async def handle(self, event: PlaybackEvent) -> None:
        # The screen is built before the memory moves on: the ending that
        # clears what last played is also the last event to name it.
        self._queue.append(screen_for(event, self._last_played))
        self._last_played = last_played_after(event, self._last_played)
        # Every event but an ending happens during a playback.
        self._between_records = isinstance(event, PlaybackEnded)
        self._wake.set()


def _unqueued(slot: IdleSlot, *, reason: str) -> None:
    journal.write(entries.EinkUnqueued(slot=slot, reason=reason))


_NOT_RUNNING = ScreenRefused("the panel is not running")
_HISTORY_OFF = ScreenRefused("the history is off")


@dataclass(frozen=True)
class _Move:
    due: float
    """On the panel's clock."""
    at: datetime
    """On the wall clock."""


@dataclass(frozen=True)
class _ScreenRequest:
    slot: IdleSlot | None
    """None for the idle rotation's next screen."""
    reply: asyncio.Future[ScreenReply]


@dataclass(frozen=True)
class _Drawn(Generic[D]):
    screen: D
    frame: Frame


class _Unpainted(Enum):
    FAILED = "failed"
    NOTHING = "nothing"


class PanelUnavailable(RuntimeError):
    pass


def _supersedes(newer: Screen, older: Screen) -> bool:
    """Only a status replacing the same kind of status, which is how a side or a
    record ends: a bare ending, then the same screen with its fact or
    suggestion. A blank never supersedes, or a prompt lift would take the
    ending down before anyone read it."""
    if isinstance(older, HeldScreen) and older.fallback_screen is not None:
        older = older.fallback_screen
    return (
        isinstance(newer, StatusScreen)
        and isinstance(older, StatusScreen)
        and newer.kind is older.kind
    )


def _screen_name(screen: Drawable) -> str:
    """An idle screen by its slot in the rotation."""
    match screen:
        case StatusScreen():
            return f"status:{screen.kind.value}"
        case CardScreen():
            return "card"
        case BlankScreen():
            return "blank"
        case _:
            return screen.slot.value
