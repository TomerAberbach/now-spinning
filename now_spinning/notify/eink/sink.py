"""The event sink: the queue, the worker, and the panel.

What to draw and when is the schedule's (:mod:`.schedule`), decided from a
:class:`PanelState` the sink holds between turns. This module is what the
schedule leaves out: the queue events land on, the worker that turns, the
clock it turns on, the thread hops, the journal and the panel itself.

Rendering and the multi-second refresh happen on a worker task of the sink's
own, never in the analysis loop's own step. Pillow and the panel's SPI both
block, so the worker hands them to a thread rather than running them itself.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace

from ... import journal
from ...config import EinkConfig
from ...journal import entries
from ...playback import PlaybackEnded, PlaybackEvent, TrackIdentified
from ...thread import to_thread
from ..sinks import STOP_DEADLINE_S, EventSink
from .display import Display, RotatedDisplay, WaveshareDisplay
from .render import Renderer
from .schedule import (
    Draw,
    PanelState,
    Partial,
    RefreshPolicy,
    Skip,
    Sleep,
    Timer,
)
from .screen import (
    Card,
    Drawable,
    Held,
    LastPlayed,
    Screen,
    Status,
    last_played,
    screen_for,
)
from .typeset import shaping_available


class PanelUnavailable(RuntimeError):
    """No panel could be opened, so the sink has nothing to draw on."""


class EinkSink(EventSink):
    """Renders playback events to an e-ink panel on a background worker."""

    def __init__(
        self,
        config: EinkConfig,
        *,
        display: Display | None = None,
        policy: RefreshPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._config = config
        self._policy = policy or RefreshPolicy()
        # Everything here is timed against how long a screen has stood, and
        # there is no caller to take a ``now`` from: the worker wakes on its
        # own.
        self._clock = clock
        self._display = display
        self._renderer: Renderer | None = None
        # Screens waiting to be drawn, oldest first. A queue rather than one
        # slot, because one analysis step can produce two, a side ending and
        # the playback ending behind it, and ``handle`` never yields, so the
        # worker sees them only once both have arrived. Superseding the first
        # is what let the end-of-side screen be dropped every time the needle
        # was lifted promptly. What a screen is worth showing for is the
        # panel's own judgement, made when it comes off the queue.
        self._queue: deque[Screen] = deque()
        self._state = PanelState(awake_since=self._clock())
        # The last track named, so a screen that follows a contextless event
        # (run-out after a gap) can still say what just played.
        self._last_played: LastPlayed | None = None
        self._wake = asyncio.Event()
        self._stopping = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None

    @property
    def _panel(self) -> Display:
        """The open panel. Set before the worker that reads it is started."""
        if self._display is None:
            raise RuntimeError("the panel is not open")
        return self._display

    @property
    def _frames(self) -> Renderer:
        """The renderer sized to the open panel."""
        if self._renderer is None:
            self._renderer = Renderer(
                self._panel.width, self._panel.height, config=self._config
            )
        return self._renderer

    @property
    def showing(self) -> Screen | None:
        """The screen the panel holds, or None while it is blank.

        Not every screen reaches the panel (a gap is held through, an
        unidentified track is deferred), so this is what was drawn rather than
        what last arrived.
        """
        return self._state.showing

    async def start(self) -> None:
        """Open the panel and start the worker.

        Raises :class:`PanelUnavailable` where no panel can be opened, so the
        dispatcher leaves the sink out. A sink started anyway would queue
        every event for the life of the process with no worker to drain it.
        """
        if self._worker is not None:
            return
        if self._display is None:
            panel = await to_thread(WaveshareDisplay.open, self._config.driver)
            if panel is None:
                raise PanelUnavailable(
                    f"no e-ink panel could be opened with driver {self._config.driver}"
                )
            self._display = (
                RotatedDisplay(panel, self._config.rotate)
                if self._config.rotate
                else panel
            )
        if not shaping_available():
            journal.write(entries.EinkUnshapedText())
        self._stopping.clear()
        self._state = replace(self._state, awake_since=self._clock())
        self._worker = asyncio.create_task(self._run(), name="eink-display")

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        panel_is_ours = True
        if self._worker is not None:
            # Ask the worker to finish rather than cancelling it outright: a
            # refresh already under way is seconds of SPI, and the closing
            # flush that follows drives the same panel. Cancelling only
            # abandons the await, so the two would overlap on the bus.
            self._stopping.set()
            self._wake.set()
            try:
                await asyncio.wait_for(self._worker, deadline_s)
            except TimeoutError:
                # The refresh outlasted the grace, and cancelling the await
                # left it writing. Leave the panel showing whatever that
                # refresh ends up drawing rather than closing across it.
                panel_is_ours = False
                journal.write(entries.EinkCloseSkipped(waited_s=deadline_s))
            except Exception:
                pass  # the worker was already dead; the panel is ours
            self._worker = None
        if self._display is not None and panel_is_ours:
            # The closing flush cycles the panel black and white; it is
            # seconds of SPI and belongs nowhere near the loop.
            await to_thread(self._display.close)

    async def handle(self, event: PlaybackEvent) -> None:
        """Queue the screen this event puts on the panel."""
        # The screen is built before the event is remembered, because the
        # ending that clears what last played is also the one that names it
        # for the last time.
        self._queue.append(screen_for(event, self._last_played))
        self._remember(event)
        self._wake.set()

    def _remember(self, event: PlaybackEvent) -> None:
        """Keep what a status screen will name as last played.

        Only an identified track says what is playing, and most events are
        not one: a side end reached through a gap is the gap's successor,
        not the track's. So the last track named stands until another is, and
        a blank screen ends that continuity: once the panel clears, nothing
        carries over to the next record.
        """
        if isinstance(event, TrackIdentified):
            self._last_played = last_played(event.now_playing)
        elif isinstance(event, PlaybackEnded):
            self._last_played = None

    # -- worker ---------------------------------------------------------------

    async def _run(self) -> None:
        while not self._stopping.is_set():
            if not self._queue:
                # Nothing queued: wait for a screen to arrive, or for whichever
                # timer comes due first. A queue with more in it is drawn a
                # screen per turn, so each one reaches the panel, and is
                # judged against what the one before it left there.
                try:
                    await asyncio.wait_for(self._wake.wait(), self._wake_interval())
                except TimeoutError:
                    pass  # nothing arrived; a timer has come due instead
            self._wake.clear()
            if self._stopping.is_set():
                break
            await self.step()

    async def step(self) -> None:
        """Draw the queued screen, or do whatever timer has come due.

        One turn of the worker. Public so a caller can drive the panel on its
        own cadence rather than the worker's, as ``Process`` and ``Album`` are
        driven.
        """
        now = self._clock()
        if (job := self._next_queued()) is not None:
            self._state = self._state.arrived(job, now)
            await self._paint(job, cause="event")
        elif (timer := self._due(now)) is not None:
            await self._do(timer.job)

    def _next_queued(self) -> Screen | None:
        """The screen to draw from the queue, if one arrived.

        A screen behind it that is the same one with more on it replaces it,
        because a refresh is seconds of flashing SPI: the end of a record
        arrives as a bare side ending and then the same screen with the
        record to play next added. Draw the later one only.
        """
        job = self._queue.popleft() if self._queue else None
        while job is not None and self._queue and _supersedes(self._queue[0], job):
            job = self._queue.popleft()
        return job

    def _due(self, now: float) -> Timer | None:
        return self._state.due(now, policy=self._policy, config=self._config)

    def _wake_interval(self) -> float | None:
        """How long the worker may wait for an event before a timer needs it.

        None where nothing is pending: a sleeping panel that has drawn
        nothing yet waits for the next event alone.
        """
        now = self._clock()
        timers = self._state.timers(now, policy=self._policy, config=self._config)
        return max(0.0, timers[0].at - now) if timers else None

    async def _do(self, job: Draw | Sleep) -> None:
        """Carry a timer's job out."""
        if isinstance(job, Sleep):
            await to_thread(self._panel.sleep)
            self._state = self._state.after_sleep()
            journal.write(entries.EinkSlept())
            return
        if job.ticks:
            self._state = self._state.ticked(self._clock())
        await self._paint(job.screen, cause=job.cause, force=job.force)

    async def _paint(self, screen: Screen, *, cause: str, force: bool = False) -> bool:
        """Draw the screen; return whether the panel was refreshed.

        ``cause`` is what asked for the draw, for the journal: an event, a
        grace elapsing on a held screen, a standing screen's hold elapsing,
        a progress tick, the anti-burn-in pass, or a held bar run out.
        ``force`` redraws (full) even if nothing changed, for the anti-burn-in
        pass, or to show a deferred unidentified track.
        """
        try:
            # A forced screen is never held: the two are a deferred status
            # screen and the one already on the panel.
            if isinstance(screen, Held):
                return await self._hold(screen.fallback)
            frame = await to_thread(self._frames.frame, screen)
            state = self._state
            refresh = state.refresh_for(
                screen,
                self._clock(),
                force=force,
                frame_has_strip=frame.progress is not None,
                policy=self._policy,
            )
            if isinstance(refresh, Skip):
                self._state = state.after_skip(refresh)
                return False
            # Read before the panel is driven, because driving it is what
            # wakes it.
            woke = state.asleep
            if isinstance(refresh, Partial) and frame.progress is not None:
                # What the panel drove, not what it was asked for: a panel that
                # cannot refresh in part right now flashes instead, and a
                # journal calling that a partial leaves a flash nobody can
                # account for.
                in_part = await to_thread(
                    self._panel.render_partial, frame.image, frame.progress
                )
            else:
                await to_thread(self._panel.render_full, frame.image)
                in_part = False
            journal.write(
                entries.EinkPainted(
                    screen=_screen_name(screen),
                    refresh="partial" if in_part else "full",
                    woke=woke,
                    cause=cause,
                )
            )
            at = self._clock()
            self._state = state = state.after_paint(screen, at, in_part=in_part)
            if (until := state.standing_until(self._policy)) is not None:
                # Nothing else will blank a standing screen: it is drawn by
                # the ending that would have, and no event follows an
                # ending. The blank it owes is read off the painted screen
                # and its hold, rather than kept in a slot something has to
                # remember to fill.
                journal.write(
                    entries.EinkStanding(
                        screen=_screen_name(screen), hold_s=round(until - at, 3)
                    )
                )
            return True
        except Exception as error:
            journal.write(entries.EinkRenderFailed.of(error))
            return False

    async def _hold(self, fallback: Status | None) -> bool:
        """Keep the screen a held event can't replace; return whether the panel
        was refreshed anyway.

        A just-started playing event with no track yet holds the prior screen
        (needle down) but carries the "unknown track" screen a timer falls back
        on if identification never lands, and the held bar is run out first.
        A gap carries none and leaves the panel alone.
        """
        if fallback is None:
            return False
        drawn = False
        if (completed := self._state.bar_completion()) is not None:
            drawn = await self._paint(completed, cause="bar_completed")
        self._state = self._state.deferring(fallback, self._clock())
        return drawn


def _screen_name(screen: Drawable) -> str:
    """What a screen is, in a word, for the journal."""
    if isinstance(screen, Status):
        return f"status:{screen.kind.value}"
    return "card" if isinstance(screen, Card) else "blank"


def _supersedes(newer: Screen, older: Screen) -> bool:
    """Whether the newer screen replaces the older rather than following it.

    Only a status screen replacing the same status screen, which is what the
    end of a record produces: the side ending holds it back, and the ending
    behind it carries the same screen with the record to play next added. A
    blank never supersedes, or a needle lifted promptly would take the end
    of side down with it before anyone read it.

    A held screen is compared as what it holds, so an ending that arrives
    before the worker has turned needs no hold at all.
    """
    if isinstance(older, Held) and older.fallback is not None:
        older = older.fallback
    return (
        isinstance(newer, Status)
        and isinstance(older, Status)
        and newer.kind is older.kind
    )
