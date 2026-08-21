"""The event sink and its refresh policy.

Refreshes are rationed to spare the eye and the panel. A full refresh, the one
that flashes black to clear ghosting, happens only when the screen's content
changes (a new track, a new state). Between those the progress bar advances by
flash-free *partial* refreshes of a thin strip around the bar, paced so a
track's ticks fit the partial budget instead of flashing partway through. The
bar only
ever grows, so the strip only sees clean white->black transitions; the panel's
partial waveform smears the black->white transitions of changing text, so the
strip carries none, only the track's fixed total duration. Repaints that would
change nothing on screen are skipped. Rendering and the multi-second refresh
happen on a worker task of the sink's own, never in the analysis loop's own
step — Pillow and the panel's SPI both block, so the worker hands them to a
thread rather than running them itself.

The panel sleeps whenever it isn't updating, and a static screen is re-drawn at
least twice a day so it can't burn in.
"""

from __future__ import annotations

import asyncio
import time
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ... import journal
from ...config import EinkConfig
from ...journal import entries
from ...playback import PlaybackEnded, PlaybackEvent, TrackIdentified
from ...thread import to_thread
from ..sinks import EventSink
from .display import Display, RotatedDisplay, WaveshareDisplay
from .render import Frame, Renderer
from .screen import (
    Blank,
    Card,
    Drawable,
    Held,
    LastPlayed,
    Screen,
    Status,
    bar,
    content_key,
    is_end_of_side,
    last_played,
    screen_for,
    signature,
)
from .typeset import shaping_available

if TYPE_CHECKING:
    pass

# How far the bar must already have run for the shown track to count as over
# once music returns unidentified. Matches the playhead's own confidence
# threshold: further back than this, the screen may still name what's playing.
_BAR_DONE_FRACTION = 0.95


@dataclass(frozen=True)
class RefreshPolicy:
    """How long the sink waits, and how often it may refresh in part.

    Every one of these is a duration the worker sits out or a count it works
    against, so a test driving the sink has to be able to say something
    shorter — settings rather than module constants, and read from an object
    the sink was handed rather than from wherever the name resolves at the
    moment it is read.
    """

    # The manual warns never to partial-refresh indefinitely, so force a full
    # refresh after this many. The bar only ever grows, which already avoids
    # residual images, and a track change usually forces one sooner; this just
    # bounds it.
    max_partials: int = 20
    # How long a static screen stays awake before sleeping. Long enough to
    # outlast inter-track gaps and a side flip without a sleep/wake cycle,
    # short enough that a truly idle panel isn't held powered (the manual's
    # damaging state) for long.
    sleep_grace_s: float = 180
    # A just-started track is held on the needle-down screen until it's
    # identified, to avoid a flash to a contextless card. If identification
    # never lands within this, show the unknown-track screen so it isn't stuck
    # there forever.
    unidentified_grace_s: float = 60
    # How long a side ending is held for the playback ending behind it, which
    # carries the fact and the record to put on next. A run-out takes about
    # twelve seconds to settle to idle, and this has to outlast that or the
    # panel flashes to a bare end-of-side screen and flashes again to the
    # same screen filled in.
    side_ending_grace_s: float = 25
    # How long the end-of-side screen stands before the panel is allowed to
    # blank. The run-out settles to idle within seconds, long enough to notice
    # the screen but not to read it, and it is the one screen asking someone
    # to get up and flip the record. Anything that isn't the panel blanking (a
    # flip, a new record) still replaces it at once.
    end_of_side_hold_s: float = 120
    # How long the record to play next stands before the panel blanks. Longer
    # than the end of side, because it is the screen someone is meant to act
    # on and acting on it means getting up and finding the record. Nothing
    # blanks it early: what follows a suggestion is either a needle drop or
    # nobody in the room.
    play_next_hold_s: float = 300
    # The manual asks for a refresh at least every 24h so a static image can't
    # burn in. Well under that, re-draw the current screen and sleep again.
    anti_burn_in_s: float = 12 * 3600


def bar_advancing(
    *, config: EinkConfig, showing: Screen | None, painted: Screen | None
) -> bool:
    """Whether the bar still has somewhere to advance to, which is what keeps
    the panel awake for ticks.

    A bar drawn full has nowhere left to go, because elapsed is clamped into
    the running time, so every later tick renders the identical screen. Ticking
    on would hold the panel awake, the manual's damaging state, for as long as
    ``playing`` lasts, redrawing a screen that cannot change.
    """
    if config.min_progress_refresh_s <= 0 or showing is None:
        return False
    progress = bar(showing)
    if progress is None:
        return False
    drawn = bar(painted) if painted is not None else None
    return drawn is None or drawn.elapsed_ms < progress.duration_ms


def bar_interval_s(
    *,
    config: EinkConfig,
    policy: RefreshPolicy,
    showing: Screen | None,
    elapsed_s: float,
    partials: int,
) -> float:
    """How often to advance the bar: the configured cadence, stretched so the
    rest of the track fits the partial-refresh budget.

    At a fixed cadence a long track exhausts the budget partway through and
    flashes a full refresh mid-song. Pacing the ticks over what's left of the
    track spends the budget evenly instead, and re-reading the count each time
    re-paces around any full refresh that intervenes.

    Stateless and clockless, like the acceptance rules: how far the screen has
    stood is handed in rather than read, so a cadence depends on nothing but
    the arguments.
    """
    configured = config.min_progress_refresh_s
    remaining_s = _bar_remaining_s(showing, elapsed_s)
    if remaining_s is None:
        return configured
    # Hold one partial back for the bar's completion at the track's end.
    budget = max(1, policy.max_partials - partials - 1)
    return max(configured, remaining_s / budget)


def _bar_remaining_s(showing: Screen | None, elapsed_s: float) -> float | None:
    """Seconds left on the bar after it has stood ``elapsed_s``, or None
    without one."""
    if showing is None:
        return None
    progress = bar(showing)
    if progress is None:
        return None
    elapsed_ms = progress.elapsed_ms + elapsed_s * 1000
    return max(0.0, (progress.duration_ms - elapsed_ms) / 1000)


@dataclass(frozen=True)
class _Timed:
    """A screen and the moment it reached that point in the sink."""

    screen: Screen
    at: float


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
        # slot, because one analysis step can produce two — a side ending and
        # the playback ending behind it — and ``handle`` never yields, so the
        # worker sees them only once both have arrived. Superseding the first
        # is what let the end-of-side screen be dropped every time the needle
        # was lifted promptly. What a screen is worth showing for is the
        # panel's own judgement, made when it comes off the queue.
        self._queue: deque[Screen] = deque()
        # The latest screen to arrive, and when: the bar advances from there.
        self._current: _Timed | None = None
        # What the panel last actually drew, and when. Not every screen reaches
        # it (a gap is held through, an unidentified track is deferred), so the
        # anti-burn-in redraw follows this rather than the latest arrival; else
        # it would force a screen deliberately never shown. Everything about
        # what is on the panel — its content key, its bar, how long the
        # end-of-side screen has stood — is read off it rather than tracked
        # alongside it.
        self._painted: _Timed | None = None
        # The last track named, so a screen that follows a contextless event
        # (run-out after a gap) can still say what just played.
        self._last_played: LastPlayed | None = None
        self._partials = 0
        self._asleep = False  # panel put to sleep after a static screen idled
        # A just-entered, not-yet-identified playing screen, held back in case
        # it resolves; a timer shows it as "unknown" if identification never lands.
        self._deferred: _Timed | None = None
        # A blank screen waiting out the end-of-side hold.
        self._blanking: Blank | None = None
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
        return self._painted.screen if self._painted is not None else None

    async def start(self) -> None:
        if self._worker is not None:
            return
        if self._display is None:
            panel = await to_thread(WaveshareDisplay.open, self._config.driver)
            if panel is None:
                return  # no panel: the sink stays a no-op for the process
            self._display = (
                RotatedDisplay(panel, self._config.rotate)
                if self._config.rotate
                else panel
            )
        if not shaping_available():
            journal.write(entries.EinkUnshapedText())
        self._stopping.clear()
        self._worker = asyncio.create_task(self._run(), name="eink-display")

    async def stop(self, *, timeout: float = 30.0) -> None:
        panel_is_ours = True
        if self._worker is not None:
            # Ask the worker to finish rather than cancelling it outright: a
            # refresh already under way is seconds of SPI, and the closing
            # flush that follows drives the same panel. Cancelling only
            # abandons the await, so the two would overlap on the bus.
            self._stopping.set()
            self._wake.set()
            try:
                await asyncio.wait_for(self._worker, timeout)
            except TimeoutError:
                # The refresh outlasted the grace, and cancelling the await
                # left it writing. Leave the panel showing whatever that
                # refresh ends up drawing rather than closing across it.
                panel_is_ours = False
                journal.write(entries.EinkCloseSkipped(waited_s=timeout))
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
        not one — a side end reached through a gap is the gap's successor,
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
                # screen per turn, so each one reaches the panel — and is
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
        """Draw the queued screen, a timer that has come due, or a progress
        tick. With nothing to draw, sleep the panel.

        One turn of the worker. Public so a caller can drive the panel on its
        own cadence rather than the worker's, as ``Process`` and ``Album`` are
        driven.
        """
        job = self._queue.popleft() if self._queue else None
        if isinstance(job, Blank) and (held := self._held_side_ending()) is not None:
            # The ending behind the side ending had nothing to add to it, so
            # what was held back is what to draw. The blank goes back on the
            # queue and waits behind it, like the one that follows any
            # screen asking to be read.
            self._queue.appendleft(job)
            job = held
        while job is not None and self._queue and _supersedes(self._queue[0], job):
            # The screen behind it is the same one with more on it, and a
            # refresh is seconds of flashing SPI. Draw the later one only.
            job = self._queue.popleft()
        if job is not None:
            self._current = _Timed(job, self._clock())
            drew = await self._paint(job, cause="event")
        elif (deferred := self._deferred) is not None and self._elapsed_since(
            deferred.at, self._deferred_grace_s(deferred.screen)
        ):
            # Nothing came to complete it: show what was held back, whether
            # that is the unknown-track screen or a bare side ending.
            drew = await self._paint(deferred.screen, cause="grace", force=True)
        elif (blanking := self._blanking) is not None and not self._still_standing():
            # The standing screen has stood long enough; let it go.
            drew = await self._paint(blanking, cause="hold_elapsed")
        elif self._progressing():
            tick = self._progress_refresh()
            drew = tick is not None and await self._paint(tick, cause="tick")
        elif self._asleep:
            # Anti-burn-in wake: redraw the static screen (a full refresh
            # wakes it), then the grace timer will sleep it again.
            painted = self._painted
            if painted is None or not self._elapsed_since(
                painted.at, self._policy.anti_burn_in_s
            ):
                return  # asleep with nothing come due; leave the panel alone
            drew = await self._paint(painted.screen, cause="anti_burn_in", force=True)
        else:
            # Grace elapsed with nothing to draw — a static screen, or the
            # blank panel at startup before any record plays. Sleep so it
            # isn't held in the manual's damaging high-voltage state; the
            # retained image (if any) stays visible.
            await to_thread(self._panel.sleep)
            self._asleep = True
            journal.write(entries.EinkSlept())
            return
        if drew:
            self._asleep = False  # a refresh wakes the panel

    def _wake_interval(self) -> float | None:
        if (deferred := self._deferred) is not None:
            # Wake to draw what was held back when its grace elapses.
            elapsed = self._clock() - deferred.at
            return max(0.0, self._deferred_grace_s(deferred.screen) - elapsed)
        if self._blanking is not None:
            # Wake to blank the panel when the standing screen's hold runs out.
            until = self._standing_until() or 0.0
            return max(0.0, until - self._clock())
        if self._asleep:
            # Wake only to re-draw a held image so it can't burn in; a panel
            # that has drawn nothing yet just waits for the next event.
            return self._policy.anti_burn_in_s if self._painted is not None else None
        if self._progressing():
            return self._progress_interval()
        # Awake and static, or blank at startup: sleep once the grace elapses.
        return self._policy.sleep_grace_s

    def _progress_interval(self) -> float:
        current = self._current
        return bar_interval_s(
            config=self._config,
            policy=self._policy,
            showing=current.screen if current is not None else None,
            elapsed_s=self._clock() - current.at if current is not None else 0.0,
            partials=self._partials,
        )

    def _progressing(self) -> bool:
        return bar_advancing(
            config=self._config,
            showing=self._current.screen if self._current is not None else None,
            painted=self.showing,
        )

    def _progress_refresh(self) -> Card | None:
        if self._current is None:
            return None
        card = self._current.screen
        if not isinstance(card, Card) or card.progress is None:
            return None
        elapsed_ms = int((self._clock() - self._current.at) * 1000)
        return replace(card, progress=card.progress.advanced_by(elapsed_ms))

    async def _complete_bar(self) -> bool:
        """Run the bar on the held screen out to the end; return whether it drew.

        Music is playing again while the screen still shows the track before
        it, so that track is over, but the local playhead stops wherever the
        gap began, often a second or two short of the listed duration, leaving
        a bar that reads as unfinished for as long as identification takes.
        Only a bar already near its end is filled: further back, the screen's
        track may still be the one that just resumed.
        """
        if self._painted is None:
            return False
        card = self._painted.screen
        if not isinstance(card, Card) or card.progress is None:
            return False
        progress = card.progress
        if progress.elapsed_ms >= progress.duration_ms:
            return False
        if progress.elapsed_ms < progress.duration_ms * _BAR_DONE_FRACTION:
            return False
        return await self._paint(
            replace(card, progress=progress.completed()), cause="bar_completed"
        )

    def _held_side_ending(self) -> Screen | None:
        """The side ending waiting for the playback ending behind it, if one
        is waiting.

        Only that one is drawn by a blank arriving. An unidentified track
        held through a needle that came up again is a screen about a record
        nobody is holding, and the blank is the right end to it.
        """
        deferred = self._deferred
        if deferred is None or not is_end_of_side(deferred.screen):
            return None
        return deferred.screen

    def _deferred_grace_s(self, screen: Screen) -> float:
        """How long the panel waits before drawing what it held back."""
        if is_end_of_side(screen):
            return self._policy.side_ending_grace_s
        return self._policy.unidentified_grace_s

    def _standing_until(self) -> float | None:
        """When the screen the panel holds may be let go, or None where it is
        not one that stands.

        Two screens ask to be read rather than reporting a state: the end of
        a side, and the record to play next. Both would otherwise be blanked
        by the ending that follows them within the same step.
        """
        painted = self._painted
        if painted is None:
            return None
        if _asks_for_a_record(painted.screen):
            return painted.at + self._policy.play_next_hold_s
        if is_end_of_side(painted.screen):
            return painted.at + self._policy.end_of_side_hold_s
        return None

    def _still_standing(self) -> bool:
        """Whether blanking would cut a standing screen short."""
        until = self._standing_until()
        return until is not None and self._clock() < until

    async def _paint(self, screen: Screen, *, cause: str, force: bool = False) -> bool:
        """Draw the screen; return whether the panel was actually refreshed.

        ``cause`` is what asked for the draw, for the journal: an event, a
        grace elapsing on a held screen, a standing screen's hold elapsing,
        a progress tick, the anti-burn-in pass, or a held bar run out.
        ``force`` redraws (full) even if nothing changed — for the anti-burn-in
        pass, or to show a deferred unidentified track.
        """
        try:
            # A forced screen is never held: the two are a deferred status
            # screen and the one already on the panel.
            if isinstance(screen, Held):
                return await self._hold(screen.fallback)
            if not force:
                if isinstance(screen, Blank) and self._still_standing():
                    # Blanking is the one thing a standing screen postpones:
                    # nothing is playing, so nothing newer is owed.
                    self._blanking = screen
                    return False
            self._blanking = None
            self._deferred = None  # a real (or forced) screen supersedes it
            painted = self._painted
            if not force and painted is not None:
                if signature(screen) == signature(painted.screen):
                    return False  # nothing visible would change; leave the panel
            frame = await to_thread(self._frames.frame, screen)
            await self._refresh(frame, screen, cause, force)
            self._painted = _Timed(screen, self._clock())
            if (until := self._standing_until()) is not None:
                # Nothing else will blank a standing screen: it is drawn by
                # the ending that would have, and no event follows an
                # ending. So the blank it replaced waits behind it, and the
                # hold above is what lets it through.
                self._blanking = Blank()
                journal.write(
                    entries.EinkStanding(
                        screen=_screen_name(screen),
                        hold_s=round(until - self._painted.at, 3),
                    )
                )
            return True
        except Exception as error:
            journal.write(
                entries.EinkRenderFailed(
                    error=repr(error), traceback=traceback.format_exc()
                )
            )
            return False

    async def _hold(self, fallback: Status | None) -> bool:
        """Keep the screen a held event can't replace; return whether the panel
        was refreshed anyway.

        A just-started playing event with no track yet holds the prior screen
        (needle down) but carries the "unknown track" screen a timer falls back
        on if identification never lands, and the held bar is run out first.
        A gap carries none and simply leaves the panel alone.
        """
        if fallback is None:
            return False
        drawn = await self._complete_bar()
        self._deferred = _Timed(fallback, self._clock())
        return drawn

    def _elapsed_since(self, at: float, seconds: float) -> bool:
        return self._clock() - at >= seconds

    async def _refresh(
        self, frame: Frame, screen: Drawable, cause: str, force: bool
    ) -> None:
        """Draw the frame, partially where the bar's strip is all that moved.

        Same track and the bar only grew: advance its strip flash-free. A new
        track/state, a backward jump, or the ghost-clear cap flashes a clean
        full refresh.
        """
        image = frame.image
        strip = frame.progress
        shown = self._painted.screen if self._painted is not None else None
        # Read before the panel is driven, because driving it is what wakes it.
        woke = self._asleep
        if (
            not force
            # Sleeping loses the base image a partial builds on, so the panel
            # would draw this in full anyway. Asking for what it will do keeps
            # the journal's account of the refresh the refresh it made.
            and not woke
            and strip is not None
            and shown is not None
            and content_key(screen) == content_key(shown)
            and _bar_grew(screen, shown)
            and self._partials < self._policy.max_partials
        ):
            # What the panel drove, not what it was asked for: a panel that
            # cannot refresh in part right now flashes instead, and a journal
            # calling that a partial leaves a flash nobody can account for.
            in_part = await to_thread(self._panel.render_partial, image, strip)
            self._partials = self._partials + 1 if in_part else 0
            journal.write(
                entries.EinkPainted(
                    screen=_screen_name(screen),
                    refresh="partial" if in_part else "full",
                    woke=woke,
                    cause=cause,
                )
            )
        else:
            await to_thread(self._panel.render_full, image)
            self._partials = 0
            journal.write(
                entries.EinkPainted(
                    screen=_screen_name(screen), refresh="full", woke=woke, cause=cause
                )
            )


def _screen_name(screen: Drawable) -> str:
    """What a screen is, in a word, for the journal."""
    if isinstance(screen, Status):
        return f"status:{screen.kind.value}"
    return "card" if isinstance(screen, Card) else "blank"


def _asks_for_a_record(screen: Screen) -> bool:
    """Whether the screen names a record to go and put on."""
    return isinstance(screen, Status) and screen.play_next is not None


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


def _bar_grew(screen: Screen, shown: Screen) -> bool:
    """Whether the bar only advanced between the two, the one direction a
    partial refresh of its strip stays clean in."""
    drawing, drawn = bar(screen), bar(shown)
    if drawing is None or drawn is None:
        return False
    return drawing.elapsed_ms >= drawn.elapsed_ms
