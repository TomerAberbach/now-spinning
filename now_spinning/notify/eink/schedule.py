"""The refresh schedule: what the panel does next, decided from what it holds.

The sink does two things that are decisions rather than I/O. With no event it
acts on a timer: a held screen's grace, a standing screen's hold, the bar's
next tick, the anti-burn-in redraw, or the sleep. Offered a screen, it picks
the refresh: the bar's strip alone, the whole panel, or nothing. Both are
functions of a :class:`PanelState` and a moment, and nothing here reads a
clock, renders a frame or drives SPI, so each verdict is checkable without a
panel.

Refreshes are rationed to spare the eye and the panel. A full refresh, the
one that flashes black to clear ghosting, happens only when the screen's
content changes (a new track, a new state). Between those the progress bar
advances by flash-free partial refreshes of a thin strip around the bar,
paced so a track's ticks fit the partial budget instead of flashing partway
through. The bar only ever grows, so the strip only sees clean white to black
transitions. The panel's partial waveform smears the black to white
transitions of changing text, so the strip contains none, only the track's
fixed total duration. A repaint that would change nothing on screen is
skipped.

The panel sleeps whenever it isn't updating, and a static screen is redrawn
at least twice a day so it can't burn in.

The timers are one list, in the order they take precedence, and that list
answers both what a turn does and when the worker must next turn, so the two
cannot disagree.

The state is frozen and every transition returns the next one, so what the
sink holds between turns is one value it replaces rather than seven fields it
keeps consistent by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from ...config import EinkConfig
from .screen import (
    Blank,
    Card,
    Drawable,
    Screen,
    Status,
    bar,
    content_key,
    is_end_of_side,
    signature,
)

# How far the bar must already have run for the shown track to count as over
# once music returns unidentified. Matches the playhead's own confidence
# threshold: further back than this, the screen may still name what's playing.
_BAR_DONE_FRACTION = 0.95


@dataclass(frozen=True)
class RefreshPolicy:
    """How long the sink waits, and how often it may refresh in part.

    Every one of these is a duration the worker sits out or a count it works
    against, so a test driving the sink has to be able to say something
    shorter: settings rather than module constants, read from an object the
    sink was handed rather than from wherever the name resolves at the moment
    it is read.
    """

    # The manual warns never to partial-refresh indefinitely, so force a full
    # refresh after this many. The bar only ever grows, which already avoids
    # residual images, and a track change forces one sooner where there is
    # one. This bounds it.
    max_partials: int = 20
    # How long a static screen stays awake before sleeping. Long enough to
    # outlast inter-track gaps and a side flip without a sleep/wake cycle,
    # short enough that an idle panel isn't held powered (the manual's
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
    # burn in. Well under that, redraw the current screen and sleep again.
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
class Timed:
    """A screen and the moment it reached that point in the sink."""

    screen: Screen
    at: float


@dataclass(frozen=True)
class Draw:
    """A screen to put on the panel, and what asked for it."""

    screen: Screen
    cause: str
    force: bool = False
    # Whether this draw is the bar's own advance, which is what re-paces the
    # next one. A journal label must stay free to be reworded.
    ticks: bool = False


@dataclass(frozen=True)
class Sleep:
    """Power the panel down; it keeps what it shows."""


@dataclass(frozen=True)
class Timer:
    """Something the sink will do on its own at ``at``, with no event."""

    at: float
    job: Draw | Sleep


@dataclass(frozen=True)
class Partial:
    """Refresh the bar's strip alone, flash-free."""


@dataclass(frozen=True)
class Full:
    """Flash the whole panel to a clean frame."""


class SkipReason(StrEnum):
    """Why an offered screen is left undrawn."""

    UNCHANGED = "unchanged"  # nothing visible would change
    STANDING = "standing"  # a blank, refused while a screen stands to be read


@dataclass(frozen=True)
class Skip:
    """Leave the panel as it is."""

    reason: SkipReason


Refresh = Partial | Full | Skip


@dataclass(frozen=True)
class PanelState:
    """What the sink knows about the panel: what it drew, what arrived, what
    is held back, and how long each has stood.

    Every timing here is a moment on the sink's own clock, handed in by
    whoever transitions the state, so a state is the same value however fast
    the clock ran to reach it.
    """

    # What the panel last drew, and when. Not every screen reaches it (a gap
    # is held through, an unidentified track is deferred), so the
    # anti-burn-in redraw follows this rather than the latest arrival, or it
    # would force a screen deliberately never shown. Everything about what is
    # on the panel, its content key, its bar, how long the end-of-side screen
    # has stood, is read off it rather than tracked alongside it.
    painted: Timed | None = None
    # The latest screen to arrive, and when: the bar advances from there.
    current: Timed | None = None
    # A just-entered, not-yet-identified playing screen, held back in case it
    # resolves; a timer shows it as "unknown" if identification never lands.
    deferred: Timed | None = None
    # Partial refreshes since the last full one, worked against the cap.
    partials: int = 0
    # Whether the panel was put to sleep after a static screen idled.
    asleep: bool = False
    # When the panel was last driven, or the sink started: a static screen
    # sleeps a grace after this.
    awake_since: float = 0.0
    # When the bar was last advanced, drawn or not: the next tick is an
    # interval after this, or after the last draw, whichever is later. A
    # tick that changed nothing visible must still move the cadence on, or
    # the worker would turn without pause.
    ticked_at: float | None = None

    @property
    def showing(self) -> Screen | None:
        """The screen the panel holds, or None while it is blank."""
        return self.painted.screen if self.painted is not None else None

    # -- transitions ---------------------------------------------------------

    def arrived(self, screen: Screen, at: float) -> PanelState:
        """A screen came off the queue."""
        return replace(self, current=Timed(screen, at))

    def deferring(self, fallback: Status, at: float) -> PanelState:
        """A held screen's fallback, kept back for a grace in case something
        completes it."""
        return replace(self, deferred=Timed(fallback, at))

    def ticked(self, at: float) -> PanelState:
        """The bar's cadence moved on, whether or not the tick drew."""
        return replace(self, ticked_at=at)

    def after_paint(self, screen: Drawable, at: float, *, in_part: bool) -> PanelState:
        """The panel drew ``screen``, in part or in full, at ``at``.

        A refresh wakes the panel and supersedes whatever was held back, and
        a full one clears the ghosting the partials were counted toward.
        """
        return replace(
            self,
            painted=Timed(screen, at),
            awake_since=at,
            deferred=None,
            partials=self.partials + 1 if in_part else 0,
            asleep=False,
        )

    def after_skip(self, skip: Skip) -> PanelState:
        """An offered screen was left undrawn.

        A screen that changed nothing still supersedes what was held back: the
        hold was for exactly what arrived. A blank a standing screen refused
        is as if it never arrived.
        """
        if skip.reason is SkipReason.STANDING:
            return self
        return replace(self, deferred=None)

    def after_sleep(self) -> PanelState:
        return replace(self, asleep=True)

    # -- decisions -----------------------------------------------------------

    def bar_completion(self) -> Card | None:
        """The held screen with its bar run out to the end, where the bar is
        near enough to it, or None.

        Music is playing again while the screen still shows the track before
        it, so that track is over, but the local playhead stops wherever the
        gap began, often a second or two short of the listed duration, leaving
        a bar that reads as unfinished for as long as identification takes.
        Only a bar already near its end is filled: further back, the screen's
        track may still be the one that just resumed.
        """
        card = self.showing
        if not isinstance(card, Card) or card.progress is None:
            return None
        progress = card.progress
        if progress.elapsed_ms >= progress.duration_ms:
            return None
        if progress.elapsed_ms < progress.duration_ms * _BAR_DONE_FRACTION:
            return None
        return replace(card, progress=progress.completed())

    def standing_until(self, policy: RefreshPolicy) -> float | None:
        """When the screen the panel holds may be let go, or None where it is
        not one that stands.

        Two screens ask to be read rather than reporting a state: the end of
        a side, and the record to play next. Both would otherwise be blanked
        by the ending that follows them within the same step.
        """
        painted = self.painted
        if painted is None:
            return None
        if _asks_for_a_record(painted.screen):
            return painted.at + policy.play_next_hold_s
        if is_end_of_side(painted.screen):
            return painted.at + policy.end_of_side_hold_s
        return None

    def refresh_for(
        self,
        screen: Drawable,
        now: float,
        *,
        force: bool,
        frame_has_strip: bool,
        policy: RefreshPolicy,
    ) -> Refresh:
        """The refresh that puts ``screen`` on the panel, or the reason none
        does.

        Same track and the bar only grew: advance its strip flash-free. A new
        track or state, a backward jump, the ghost-clear cap, or a panel that
        slept flashes a clean full refresh. ``force`` redraws in full even if
        nothing changed, for the anti-burn-in pass or to show a deferred
        unidentified track. Blanking is the one thing a standing screen
        refuses: nothing is playing, so nothing newer is owed, and the hold
        blanks the panel itself when it runs out.
        """
        if force:
            return Full()
        if isinstance(screen, Blank) and self._standing(now, policy):
            return Skip(SkipReason.STANDING)
        painted = self.painted
        if painted is not None and signature(screen) == signature(painted.screen):
            return Skip(SkipReason.UNCHANGED)
        if (
            # Sleeping loses the base image a partial builds on, so the panel
            # would draw this in full anyway. Asking for what it will do keeps
            # the journal's account of the refresh the refresh it made.
            not self.asleep
            and frame_has_strip
            and painted is not None
            and content_key(screen) == content_key(painted.screen)
            and _bar_grew(screen, painted.screen)
            and self.partials < policy.max_partials
        ):
            return Partial()
        return Full()

    def timers(
        self, now: float, *, policy: RefreshPolicy, config: EinkConfig
    ) -> list[Timer]:
        """Everything the sink will do with no event, in the order it takes
        precedence, each with the moment it is due.

        One list answers both what to do on a turn and when the worker must
        next turn, so the two cannot disagree: a blank the step would draw
        is a blank the worker wakes for.
        """
        timers: list[Timer] = []
        if (deferred := self.deferred) is not None:
            # Nothing came to complete what was held back: show it, whether
            # that is the unknown-track screen or a bare side ending.
            timers.append(
                Timer(
                    at=deferred.at + _grace_s(policy, deferred.screen),
                    job=Draw(deferred.screen, cause="grace", force=True),
                )
            )
        if (until := self.standing_until(policy)) is not None:
            # The standing screen has stood long enough; let it go.
            timers.append(Timer(at=until, job=Draw(Blank(), cause="hold_elapsed")))
        if (tick := self._progress_tick(now, policy, config)) is not None:
            timers.append(tick)
        if self.asleep:
            # Redraw a held image so it can't burn in (a full refresh wakes
            # the panel), then the grace sleeps it again. A panel that has
            # drawn nothing yet waits for the next event.
            if (painted := self.painted) is not None:
                timers.append(
                    Timer(
                        at=painted.at + policy.anti_burn_in_s,
                        job=Draw(painted.screen, cause="anti_burn_in", force=True),
                    )
                )
        else:
            # Awake and static, or blank at startup: sleep once the grace
            # elapses, so the panel isn't held in the manual's damaging
            # high-voltage state. The retained image (if any) stays visible.
            timers.append(
                Timer(at=self.awake_since + policy.sleep_grace_s, job=Sleep())
            )
        return timers

    def due(
        self, now: float, *, policy: RefreshPolicy, config: EinkConfig
    ) -> Timer | None:
        """The timer that has come due, if any, in the order they take
        precedence."""
        return next(
            (t for t in self.timers(now, policy=policy, config=config) if t.at <= now),
            None,
        )

    def _standing(self, now: float, policy: RefreshPolicy) -> bool:
        """Whether blanking would cut a standing screen short."""
        until = self.standing_until(policy)
        return until is not None and now < until

    def _progress_tick(
        self, now: float, policy: RefreshPolicy, config: EinkConfig
    ) -> Timer | None:
        """The bar's next advance, where it still has somewhere to go.

        Due an interval after the bar last moved, with the bar as it will
        stand then, so a turn that comes early draws nothing.
        """
        current = self.current
        if current is None or not bar_advancing(
            config=config, showing=current.screen, painted=self.showing
        ):
            return None
        card = current.screen
        if not isinstance(card, Card) or card.progress is None:
            return None
        since = max(
            current.at,
            self.painted.at if self.painted is not None else current.at,
            self.ticked_at if self.ticked_at is not None else current.at,
        )
        interval = bar_interval_s(
            config=config,
            policy=policy,
            showing=card,
            elapsed_s=since - current.at,
            partials=self.partials,
        )
        at = since + interval
        elapsed_ms = int((max(now, at) - current.at) * 1000)
        ticked = replace(card, progress=card.progress.advanced_by(elapsed_ms))
        return Timer(at=at, job=Draw(ticked, cause="tick", ticks=True))


def _grace_s(policy: RefreshPolicy, screen: Screen) -> float:
    """How long the panel waits before drawing what it held back."""
    if is_end_of_side(screen):
        return policy.side_ending_grace_s
    return policy.unidentified_grace_s


def _asks_for_a_record(screen: Screen) -> bool:
    """Whether the screen names a record to go and put on."""
    return isinstance(screen, Status) and screen.play_next is not None


def _bar_grew(screen: Screen, shown: Screen) -> bool:
    """Whether the bar only advanced between the two, the one direction a
    partial refresh of its strip stays clean in."""
    drawing, drawn = bar(screen), bar(shown)
    if drawing is None or drawn is None:
        return False
    return drawing.elapsed_ms >= drawn.elapsed_ms
