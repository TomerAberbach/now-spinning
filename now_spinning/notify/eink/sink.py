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

Everything the sink does with no event is a timer: a held screen's grace, a
standing screen's hold, the bar's next tick, the anti-burn-in redraw, and the
sleep. One list of them, in the order they take precedence, answers both what
a turn does and when the worker must next turn, so the two cannot disagree.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace

from ... import journal
from ...config import EinkConfig
from ...journal import entries
from ...playback import PlaybackEnded, PlaybackEvent, TrackIdentified
from ...thread import to_thread
from ..sinks import STOP_DEADLINE_S, EventSink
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


@dataclass(frozen=True)
class _Draw:
    """A screen to put on the panel, and what asked for it."""

    screen: Screen
    cause: str
    force: bool = False
    # Whether this draw is the bar's own advance, which is what re-paces the
    # next one. A journal label must stay free to be reworded.
    ticks: bool = False


@dataclass(frozen=True)
class _Sleep:
    """Power the panel down; it keeps what it shows."""


@dataclass(frozen=True)
class _Timer:
    """Something the sink will do on its own at ``at``, with no event."""

    at: float
    job: _Draw | _Sleep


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
        # When the panel was last driven, or the sink started: a static
        # screen sleeps a grace after this.
        self._awake_since = self._clock()
        # When the bar was last advanced, drawn or not: the next tick is an
        # interval after this, or after the last draw, whichever is later. A
        # tick that changed nothing visible must still move the cadence on,
        # or the worker would turn without pause.
        self._ticked_at: float | None = None
        # A just-entered, not-yet-identified playing screen, held back in case
        # it resolves; a timer shows it as "unknown" if identification never lands.
        self._deferred: _Timed | None = None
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
        self._awake_since = self._clock()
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
        """Draw the queued screen, or do whatever timer has come due.

        One turn of the worker. Public so a caller can drive the panel on its
        own cadence rather than the worker's, as ``Process`` and ``Album`` are
        driven.
        """
        now = self._clock()
        if (job := self._next_queued()) is not None:
            self._current = _Timed(job, now)
            drew = await self._paint(job, cause="event")
        elif (timer := self._due(now)) is not None:
            drew = await self._do(timer.job)
        else:
            return
        if drew:
            self._asleep = False  # a refresh wakes the panel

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

    def _due(self, now: float) -> _Timer | None:
        """The timer that has come due, if any, in the order they take
        precedence."""
        return next((t for t in self._timers(now) if t.at <= now), None)

    def _wake_interval(self) -> float | None:
        """How long the worker may wait for an event before a timer needs it.

        None where nothing is pending: a sleeping panel that has drawn
        nothing yet waits for the next event alone.
        """
        now = self._clock()
        timers = self._timers(now)
        return max(0.0, timers[0].at - now) if timers else None

    def _timers(self, now: float) -> list[_Timer]:
        """Everything the sink will do with no event, in the order it takes
        precedence, each with the moment it is due.

        One list answers both what to do on a turn and when the worker must
        next turn, so the two cannot disagree: a blank the step would draw
        is a blank the worker wakes for.
        """
        timers: list[_Timer] = []
        if (deferred := self._deferred) is not None:
            # Nothing came to complete what was held back: show it, whether
            # that is the unknown-track screen or a bare side ending.
            timers.append(
                _Timer(
                    at=deferred.at + self._deferred_grace_s(deferred.screen),
                    job=_Draw(deferred.screen, cause="grace", force=True),
                )
            )
        if (until := self._standing_until()) is not None:
            # The standing screen has stood long enough; let it go.
            timers.append(_Timer(at=until, job=_Draw(Blank(), cause="hold_elapsed")))
        if (tick := self._progress_tick(now)) is not None:
            timers.append(tick)
        if self._asleep:
            # Redraw a held image so it can't burn in (a full refresh wakes
            # the panel), then the grace sleeps it again. A panel that has
            # drawn nothing yet just waits for the next event.
            if (painted := self._painted) is not None:
                timers.append(
                    _Timer(
                        at=painted.at + self._policy.anti_burn_in_s,
                        job=_Draw(painted.screen, cause="anti_burn_in", force=True),
                    )
                )
        else:
            # Awake and static, or blank at startup: sleep once the grace
            # elapses, so the panel isn't held in the manual's damaging
            # high-voltage state. The retained image (if any) stays visible.
            timers.append(
                _Timer(at=self._awake_since + self._policy.sleep_grace_s, job=_Sleep())
            )
        return timers

    async def _do(self, job: _Draw | _Sleep) -> bool:
        """Carry a timer's job out; return whether the panel was refreshed."""
        if isinstance(job, _Sleep):
            await to_thread(self._panel.sleep)
            self._asleep = True
            journal.write(entries.EinkSlept())
            return False
        if job.ticks:
            self._ticked_at = self._clock()
        return await self._paint(job.screen, cause=job.cause, force=job.force)

    def _progress_tick(self, now: float) -> _Timer | None:
        """The bar's next advance, where it still has somewhere to go.

        Due an interval after the bar last moved, with the bar as it will
        stand then, so a turn that comes early draws nothing.
        """
        current = self._current
        if current is None or not bar_advancing(
            config=self._config, showing=current.screen, painted=self.showing
        ):
            return None
        card = current.screen
        if not isinstance(card, Card) or card.progress is None:
            return None
        since = max(
            current.at,
            self._painted.at if self._painted is not None else current.at,
            self._ticked_at if self._ticked_at is not None else current.at,
        )
        interval = bar_interval_s(
            config=self._config,
            policy=self._policy,
            showing=card,
            elapsed_s=since - current.at,
            partials=self._partials,
        )
        at = since + interval
        elapsed_ms = int((max(now, at) - current.at) * 1000)
        ticked = replace(card, progress=card.progress.advanced_by(elapsed_ms))
        return _Timer(at=at, job=_Draw(ticked, cause="tick", ticks=True))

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
            if not force and isinstance(screen, Blank) and self._still_standing():
                # Blanking is the one thing a standing screen refuses: nothing
                # is playing, so nothing newer is owed, and the hold blanks
                # the panel itself when it runs out.
                return False
            self._deferred = None  # a real (or forced) screen supersedes it
            painted = self._painted
            if not force and painted is not None:
                if signature(screen) == signature(painted.screen):
                    return False  # nothing visible would change; leave the panel
            frame = await to_thread(self._frames.frame, screen)
            await self._refresh(frame, screen, cause, force)
            self._painted = _Timed(screen, self._clock())
            self._awake_since = self._painted.at
            if (until := self._standing_until()) is not None:
                # Nothing else will blank a standing screen: it is drawn by
                # the ending that would have, and no event follows an
                # ending. The blank it owes is read off the painted screen
                # and its hold, rather than kept in a slot something has to
                # remember to fill.
                journal.write(
                    entries.EinkStanding(
                        screen=_screen_name(screen),
                        hold_s=round(until - self._painted.at, 3),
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
        A gap carries none and simply leaves the panel alone.
        """
        if fallback is None:
            return False
        drawn = await self._complete_bar()
        self._deferred = _Timed(fallback, self._clock())
        return drawn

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
