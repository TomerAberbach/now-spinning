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
step, and only the latest frame is drawn — Pillow and the panel's SPI both
block, so the worker hands them to a thread rather than running them itself.

The panel sleeps whenever it isn't updating, and a static screen is re-drawn at
least twice a day so it can't burn in.
"""

from __future__ import annotations

import asyncio
import time
import traceback
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ... import journal
from ...config import EinkConfig
from ...events.playback import PlaybackEnded, PlaybackEvent
from ...journal import records
from ...thread import to_thread
from .display import Display, WaveshareDisplay
from .render import Frame, Renderer
from .screen import (
    Blank,
    Card,
    Drawable,
    Held,
    Screen,
    Status,
    StatusKind,
    bar,
    content_key,
    screen_for,
    signature,
)
from .typeset import shaping_available

if TYPE_CHECKING:
    from PIL.Image import Image

# The manual warns never to partial-refresh indefinitely, so force a full
# refresh after this many. The bar only ever grows, which already avoids
# residual images, and a track change usually forces one sooner; this just
# bounds it.
_MAX_PARTIALS = 20

# The manual asks for a refresh at least every 24h so a static image can't burn
# in. Well under that, re-draw the current screen and sleep again.
_ANTI_BURN_IN_S = 12 * 3600

# How long a static screen stays awake before sleeping. Long enough to outlast
# inter-track gaps and a side flip without a sleep/wake cycle, short enough that
# a truly idle panel isn't held powered (the manual's damaging state) for long.
_SLEEP_GRACE_S = 180

# A just-started track is held on the needle-down screen until it's identified,
# to avoid a flash to a contextless card. If identification never lands within
# this, show the unknown-track screen so it isn't stuck there forever.
_UNIDENTIFIED_GRACE_S = 60

# How long the end-of-side screen stands before the panel is allowed to blank.
# The run-out settles to idle within seconds, long enough to notice the screen
# but not to read it, and it is the one screen asking someone to get up and
# flip the record. Anything that isn't the panel blanking (a flip, a new
# record) still replaces it at once.
_END_OF_SIDE_HOLD_S = 120

# How far the bar must already have run for the shown track to count as over
# once music returns unidentified. Matches the playhead's own confidence
# threshold: further back than this, the screen may still name what's playing.
_BAR_DONE_FRACTION = 0.95


@dataclass(frozen=True)
class _Timed:
    """A screen and the moment it reached that point in the sink."""

    screen: Screen
    at: float


class EinkSink:
    """Renders playback events to an e-ink panel on a background worker."""

    def __init__(self, config: EinkConfig, *, display: Display | None = None):
        self._config = config
        self._display = display
        self._renderer: Renderer | None = None
        self._pending: Screen | None = None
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
        # The last event carrying track context, so a screen that follows a
        # contextless one (run-out after a gap) can still name what just played.
        self._last_identified: PlaybackEvent | None = None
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
        """The renderer sized to the open panel, set alongside it."""
        if self._renderer is None:
            raise RuntimeError("the panel is not open")
        return self._renderer

    async def start(self) -> None:
        if self._worker is not None:
            return
        if self._display is None:
            self._display = await to_thread(WaveshareDisplay.open, self._config.driver)
        if self._display is None:
            return  # no panel: the sink stays a no-op for the run
        if not shaping_available():
            journal.write(records.EinkUnshapedText())
        self._renderer = Renderer(*self._logical_size(), config=self._config)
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
                journal.write(records.EinkCloseSkipped(waited_s=timeout))
            except Exception:
                pass  # the worker was already dead; the panel is ours
            self._worker = None
        if self._display is not None and panel_is_ours:
            # The closing flush cycles the panel black and white; it is
            # seconds of SPI and belongs nowhere near the loop.
            await to_thread(self._display.close)

    async def handle(
        self, event: PlaybackEvent, previous: PlaybackEvent | None
    ) -> None:
        """Queue the latest screen; older unrendered ones drop."""
        self._pending = screen_for(event, self._context_for(event, previous))
        self._wake.set()

    def _context_for(
        self, event: PlaybackEvent, previous: PlaybackEvent | None
    ) -> PlaybackEvent | None:
        """The event a status screen should name as last played.

        Only an identified track carries context, so the immediate
        predecessor often has none — a side end reached through a gap sees the
        gap, not the track before it. Falling back to the last event that did
        keeps the "last played" line through those. A blank screen ends the
        run: once the panel clears, nothing carries over to the next record.
        """
        if getattr(event, "now_playing", None):
            self._last_identified = event
        elif isinstance(event, PlaybackEnded):
            self._last_identified = None
        elif previous is None or not getattr(previous, "now_playing", None):
            return self._last_identified
        return previous

    # -- worker ---------------------------------------------------------------

    async def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                await asyncio.wait_for(self._wake.wait(), self._wake_interval())
            except TimeoutError:
                pass  # nothing arrived; a timer has come due instead
            self._wake.clear()
            if self._stopping.is_set():
                break
            await self._draw_whatever_is_due()

    async def _draw_whatever_is_due(self) -> None:
        """Draw the queued screen, a timer that has come due, or a progress
        tick; with nothing to draw, sleep the panel."""
        job, self._pending = self._pending, None
        if job is not None:
            self._current = _Timed(job, time.monotonic())
            drew = await self._paint(job)
        elif (deferred := self._deferred) is not None and _elapsed_since(
            deferred.at, _UNIDENTIFIED_GRACE_S
        ):
            # Identification never landed: show the unknown-track screen.
            drew = await self._paint(deferred.screen, force=True)
        elif (
            blanking := self._blanking
        ) is not None and not self._within_end_of_side_hold():
            # The end-of-side screen has stood long enough; let it go.
            drew = await self._paint(blanking)
        elif self._progressing():
            tick = self._progress_refresh()
            drew = tick is not None and await self._paint(tick)
        elif self._asleep:
            # Anti-burn-in wake: redraw the static screen (a full refresh
            # wakes it), then the grace timer will sleep it again.
            drew = self._painted is not None and await self._paint(
                self._painted.screen, force=True
            )
        else:
            # Grace elapsed with nothing to draw — a static screen, or the
            # blank panel at startup before any record plays. Sleep so it
            # isn't held in the manual's damaging high-voltage state; the
            # retained image (if any) stays visible.
            await to_thread(self._panel.sleep)
            self._asleep = True
            return
        if drew:
            self._asleep = False  # a refresh wakes the panel

    def _wake_interval(self) -> float | None:
        if self._deferred is not None:
            # Wake to show the unknown-track screen when the grace elapses.
            elapsed = time.monotonic() - self._deferred.at
            return max(0.0, _UNIDENTIFIED_GRACE_S - elapsed)
        if self._blanking is not None:
            # Wake to blank the panel when the end-of-side hold runs out.
            until = self._end_of_side_hold_until() or 0.0
            return max(0.0, until - time.monotonic())
        if self._asleep:
            # Wake only to re-draw a held image so it can't burn in; a panel
            # that has drawn nothing yet just waits for the next event.
            return _ANTI_BURN_IN_S if self._painted is not None else None
        if self._progressing():
            return self._progress_interval()
        # Awake and static, or blank at startup: sleep once the grace elapses.
        return _SLEEP_GRACE_S

    def _progress_interval(self) -> float:
        """How often to advance the bar: the configured cadence, stretched so
        the rest of the track fits the partial-refresh budget.

        At a fixed cadence a long track exhausts the budget partway through and
        flashes a full refresh mid-song. Pacing the ticks over what's left of
        the track spends the budget evenly instead, and re-reading the count
        each time re-paces around any full refresh that intervenes.
        """
        configured = self._config.progress_refresh_s
        remaining_s = self._progress_remaining_s()
        if remaining_s is None:
            return configured
        # Hold one partial back for the bar's completion at the track's end.
        budget = max(1, _MAX_PARTIALS - self._partials - 1)
        return max(configured, remaining_s / budget)

    def _progress_remaining_s(self) -> float | None:
        """Seconds left on the bar, or None without one."""
        if self._current is None:
            return None
        progress = bar(self._current.screen)
        if progress is None:
            return None
        elapsed_ms = progress.elapsed_ms + (time.monotonic() - self._current.at) * 1000
        return max(0.0, (progress.duration_ms - elapsed_ms) / 1000)

    def _progressing(self) -> bool:
        """True while the bar still has somewhere to advance to, which is what
        keeps the panel awake for ticks.

        A bar drawn full has nowhere left to go: elapsed is clamped into the
        running time, so every later tick renders the identical screen. Ticking
        on would hold the panel awake — the manual's damaging state — for as
        long as ``playing`` lasts, redrawing a screen that cannot change.
        """
        if self._config.progress_refresh_s <= 0 or self._current is None:
            return False
        progress = bar(self._current.screen)
        if progress is None:
            return False
        painted = bar(self._painted.screen) if self._painted is not None else None
        return painted is None or painted.elapsed_ms < progress.duration_ms

    def _progress_refresh(self) -> Card | None:
        if self._current is None:
            return None
        card = self._current.screen
        if not isinstance(card, Card) or card.progress is None:
            return None
        elapsed_ms = int((time.monotonic() - self._current.at) * 1000)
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
        return await self._paint(replace(card, progress=progress.completed()))

    def _end_of_side_hold_until(self) -> float | None:
        """When the end-of-side screen may be let go, or None when that isn't
        what the panel shows."""
        painted = self._painted
        if painted is None or not _is_end_of_side(painted.screen):
            return None
        return painted.at + _END_OF_SIDE_HOLD_S

    def _within_end_of_side_hold(self) -> bool:
        """Whether blanking would cut the end-of-side screen short."""
        until = self._end_of_side_hold_until()
        return until is not None and time.monotonic() < until

    async def _paint(self, screen: Screen, *, force: bool = False) -> bool:
        """Draw the screen; return whether the panel was actually refreshed.

        ``force`` redraws (full) even if nothing changed — for the anti-burn-in
        pass, or to show a deferred unidentified track.
        """
        try:
            # A forced screen is never held: the two are a deferred status
            # screen and the one already on the panel.
            if isinstance(screen, Held):
                return await self._hold(screen.fallback)
            if not force:
                if isinstance(screen, Blank) and self._within_end_of_side_hold():
                    # Blanking is the one thing the end-of-side screen
                    # postpones: nothing is playing, so nothing newer is owed.
                    self._blanking = screen
                    return False
            self._blanking = None
            self._deferred = None  # a real (or forced) screen supersedes it
            painted = self._painted
            if not force and painted is not None:
                if signature(screen) == signature(painted.screen):
                    return False  # nothing visible would change; leave the panel
            frame = await to_thread(self._frames.frame, screen)
            await self._refresh(frame, screen, force)
            self._painted = _Timed(screen, time.monotonic())
            return True
        except Exception as error:
            journal.write(
                records.EinkRenderFailed(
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
        self._deferred = _Timed(fallback, time.monotonic())
        return drawn

    async def _refresh(self, frame: Frame, screen: Drawable, force: bool) -> None:
        """Draw the frame, partially where the bar's band is all that moved.

        Same track and the bar only grew: advance its band flash-free. A new
        track/state, a backward jump, or the ghost-clear cap flashes a clean
        full refresh.
        """
        image = frame.image
        if self._config.rotate:
            image = await to_thread(_rotated, image, self._config.rotate)
        box = self._native_box(frame.progress)
        shown = self._painted.screen if self._painted is not None else None
        if (
            not force
            and box is not None
            and shown is not None
            and content_key(screen) == content_key(shown)
            and _bar_grew(screen, shown)
            and self._partials < _MAX_PARTIALS
        ):
            await to_thread(self._panel.render_partial, image, box)
            self._partials += 1
        else:
            await to_thread(self._panel.render_full, image)
            self._partials = 0

    def _native_box(
        self, box: tuple[int, int, int, int] | None
    ) -> tuple[int, int, int, int] | None:
        """The band in the panel's own coordinates, or None if partial refresh
        doesn't apply (no band, or a rotation that swaps axes so the band is no
        longer full-width)."""
        if box is None:
            return None
        rotate = self._config.rotate
        if rotate == 0:
            return box
        if rotate == 180:
            lw, lh = self._logical_size()
            x0, y0, x1, y1 = box
            return (lw - x1, lh - y1, lw - x0, lh - y0)
        return None  # 90/270 swap axes; fall back to a full refresh

    def _logical_size(self) -> tuple[int, int]:
        w, h = self._panel.width, self._panel.height
        return (h, w) if self._config.rotate in (90, 270) else (w, h)


def _rotated(image: Image, degrees: int) -> Image:
    return image.rotate(degrees, expand=True)


def _elapsed_since(at: float, seconds: float) -> bool:
    return time.monotonic() - at >= seconds


def _is_end_of_side(screen: Screen) -> bool:
    return isinstance(screen, Status) and screen.kind is StatusKind.END_OF_SIDE


def _bar_grew(screen: Screen, shown: Screen) -> bool:
    """Whether the bar only advanced between the two, the one direction a
    partial refresh of its band stays clean in."""
    drawing, drawn = bar(screen), bar(shown)
    if drawing is None or drawn is None:
        return False
    return drawing.elapsed_ms >= drawn.elapsed_ms
