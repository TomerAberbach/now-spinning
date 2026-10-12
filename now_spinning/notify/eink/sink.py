from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace

from ... import journal
from ...config import EinkConfig
from ...journal import entries
from ...playback import PlaybackEvent, SuggestedRelease
from ...thread import to_thread
from ..sinks import STOP_DEADLINE_S, EventSink
from .idle import IdleMemory, IdleScreens
from .panel import Panel, open_panel
from .render import Frame, FrameRenderer
from .schedule import (
    Awake,
    DrawJob,
    FullRefresh,
    IdleJob,
    PanelState,
    PanelTimer,
    PartialRefresh,
    RefreshPolicy,
    SkippedRefresh,
    SleepJob,
)
from .screen import (
    BlankScreen,
    CardScreen,
    CoverScreen,
    Drawable,
    HeldScreen,
    IdleScreen,
    LastTrackLine,
    ListeningScreen,
    Screen,
    StatusScreen,
    last_played_after,
    screen_for,
)
from .typeset import shaping_available


class EinkSink(EventSink):
    def __init__(
        self,
        config: EinkConfig,
        *,
        panel: Panel | None = None,
        policy: RefreshPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        idle_screens: IdleScreens | None = None,
    ):
        """``idle_screens``'s wall clock places the night as well as the
        screens' days."""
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
        self._idle_memory = IdleMemory()
        self._cover_fetch: asyncio.Task[_FetchOutcome] | _FetchFailed | None = None
        """The suggested record's, superseded by the next suggestion's: under
        way or finished until the worker acts on it, then how it failed."""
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
        self._worker = asyncio.create_task(self._run(), name="eink-panel")

    async def _recall(self) -> None:
        """Start the idle rotation from the history, so a restart between
        records leaves the panel showing something."""
        if self._idle_memory.last_record is not None:
            return
        try:
            recalled = await to_thread(self._idle_screens.recalled)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="eink.recall"))
            return
        if recalled is None:
            return
        self._idle_memory = recalled
        rotates_at = self._clock()
        if (
            recalled.last_record is not None
            and recalled.last_record.suggestion is not None
        ):
            self._start_cover_fetch(recalled.last_record.suggestion)
            # Moved up once the fetch finishes.
            rotates_at += self._policy.cover_wait_s
        self._state = self._state.rotating_at(rotates_at)

    async def _run(self) -> None:
        # On the worker, so reading the history keeps the process waiting on
        # nothing.
        await self._recall()
        while not self._stopping.is_set():
            if not self._queue:
                try:
                    await asyncio.wait_for(self._wake.wait(), self._wake_interval())
                except TimeoutError:
                    pass
            self._wake.clear()
            if self._stopping.is_set():
                break
            await self.step()

    def _wake_interval(self) -> float | None:
        now = self._clock()
        timers = self._state.timers(now, policy=self._policy)
        if not timers:
            return None
        return max(0.0, min(timer.at for timer in timers) - now)

    async def step(self) -> None:
        now = self._clock()
        if isinstance(fetch := self._cover_fetch, asyncio.Task) and fetch.done():
            self._after_cover_fetch(fetch.result(), now)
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
            return
        if (timer := self._due(now)) is not None:
            await self._do(timer.job)

    def _after_cover_fetch(self, outcome: _FetchOutcome, now: float) -> None:
        """A failure is kept for the retry."""
        if isinstance(outcome, _FetchFailed):
            self._cover_fetch, kept = outcome, False
        else:
            self._cover_fetch, kept = None, outcome
        self._state = self._state.after_cover_fetch(now, kept=kept)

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
        self._state = self._state.deferring(fallback_screen, self._clock())

    def _due(self, now: float) -> PanelTimer | None:
        return self._state.due(now, policy=self._policy)

    async def _do(self, job: DrawJob | SleepJob | IdleJob) -> None:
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
        wake the panel in it."""
        night = self._idle_screens.night_left(
            start_hour=self._config.night_start_hour,
            end_hour=self._config.night_end_hour,
        )
        if night is None:
            await self._paint_idle(cause="idle")
            return
        resumes_at = self._clock() + night.total_seconds()
        self._state = self._state.idle_held_until(resumes_at)
        journal.write(entries.EinkNight(resumes_in_s=round(night.total_seconds())))

    async def _paint_idle(self, *, cause: str) -> None:
        self._retry_cover_fetch()
        showing, last_record = self.showing, self._idle_memory.last_record
        try:
            screen = await to_thread(
                self._idle_screens.next_screen, showing, last_record
            )
        except Exception as error:
            self._failed(error)
            return
        if isinstance(screen, BlankScreen) and isinstance(showing, BlankScreen | None):
            # Nothing to show and nothing shown: a blank would only flash.
            self._state = self._state.rotating_at(None)
            return
        # Forced, so the rotation's time restarts even where the screen is the
        # one it replaces.
        await self._paint(screen, cause=cause, force=True)

    async def _paint(
        self, screen: Drawable, *, cause: str, force: bool = False
    ) -> None:
        try:
            frame = await to_thread(self._frame_renderer.frame, screen)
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
                return
            woke = state.asleep
            in_part = await self._drive(frame, refresh)
            at = self._clock()
            self._state = state = state.after_paint(screen, at, in_part=in_part)
            self._record(screen, state, at, in_part=in_part, woke=woke, cause=cause)
        except Exception as error:
            self._failed(error)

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

    async def _drive(self, frame: Frame, refresh: PartialRefresh | FullRefresh) -> bool:
        if isinstance(refresh, PartialRefresh) and frame.strip is not None:
            return await to_thread(
                self._opened_panel.render_partial, frame.image, frame.strip
            )
        await to_thread(self._opened_panel.render_full, frame.image)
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
                    screen=_screen_name(screen), hold_s=round(until - at, 3)
                )
            )

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        try:
            async with asyncio.timeout(deadline_s):
                await self._close()
        except TimeoutError:
            # The refresh under way is cancelled, still running on its thread,
            # so the panel is left as it was and keeps whatever that draws.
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
        # After the worker, which may start a fetch until it finishes.
        await self._cancel_cover_fetch()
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
        self._remember(event)
        self._wake.set()

    def _remember(self, event: PlaybackEvent) -> None:
        previous = _suggested_release_id(self._idle_memory)
        self._idle_memory = self._idle_memory.after(event)
        last_record = self._idle_memory.last_record
        if (
            last_record is not None
            and last_record.suggestion is not None
            and _suggested_release_id(self._idle_memory) != previous
        ):
            self._start_cover_fetch(last_record.suggestion)

    def _retry_cover_fetch(self) -> None:
        """Once a retry interval has passed, so the move a failed fetch
        releases at a start does not ask again at once."""
        failed = self._cover_fetch
        suggestion = _suggestion(self._idle_memory)
        if (
            isinstance(failed, _FetchFailed)
            and suggestion is not None
            and self._clock() - failed.at >= self._policy.retry_after_failure_s
        ):
            self._start_cover_fetch(suggestion)

    async def _cancel_cover_fetch(self) -> None:
        """Awaited before the covers close, so no fetch reaches a closed
        client. The covers close for good, as the webhook's client does."""
        if isinstance(fetch := self._cover_fetch, asyncio.Task):
            fetch.cancel()
            await asyncio.gather(fetch, return_exceptions=True)

    def _start_cover_fetch(self, suggestion: SuggestedRelease) -> None:
        if isinstance(fetch := self._cover_fetch, asyncio.Task):
            fetch.cancel()
        self._cover_fetch = asyncio.create_task(
            self._fetch_cover(suggestion), name="eink-cover"
        )

    async def _fetch_cover(self, suggestion: SuggestedRelease) -> _FetchOutcome:
        """Whether the fetch kept a cover, or when it failed."""
        try:
            outcome = await self._idle_screens.fetch_cover(suggestion)
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="cover"))
            outcome = _FetchFailed(at=self._clock())
        self._wake.set()
        return outcome


@dataclass(frozen=True)
class _FetchFailed:
    at: float


_FetchOutcome = bool | _FetchFailed


class PanelUnavailable(RuntimeError):
    pass


def _supersedes(newer: Screen, older: Screen) -> bool:
    """Only a status replacing the same kind of status, which is how a record
    ends: a bare side ending, then the same screen with the record to play
    next. A blank never supersedes, or a prompt lift would take the end of
    side down before anyone read it."""
    if isinstance(older, HeldScreen) and older.fallback_screen is not None:
        older = older.fallback_screen
    return (
        isinstance(newer, StatusScreen)
        and isinstance(older, StatusScreen)
        and newer.kind is older.kind
    )


def _suggestion(idle_memory: IdleMemory) -> SuggestedRelease | None:
    last_record = idle_memory.last_record
    return None if last_record is None else last_record.suggestion


def _suggested_release_id(idle_memory: IdleMemory) -> int | None:
    suggestion = _suggestion(idle_memory)
    return None if suggestion is None else suggestion.release.discogs_id


def _screen_name(screen: Drawable) -> str:
    match screen:
        case StatusScreen():
            return f"status:{screen.kind.value}"
        case CardScreen():
            return "card"
        case BlankScreen():
            return "blank"
        case ListeningScreen():
            return "listening"
        case CoverScreen():
            return "cover"
