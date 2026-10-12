from __future__ import annotations

from dataclasses import dataclass, replace
from math import inf
from typing import Generic, TypeVar

from .screen import (
    BlankScreen,
    CardScreen,
    Drawable,
    ListeningScreen,
    Screen,
    StatusScreen,
    bar,
    is_end_of_record,
    is_end_of_side,
    is_idle,
)

S = TypeVar("S", bound=Screen)


@dataclass(frozen=True)
class Timed(Generic[S]):
    screen: S
    at: float


@dataclass(frozen=True, kw_only=True)
class RefreshPolicy:
    max_partials: int = 20
    """The manual forbids partial refreshes without end."""
    sleep_grace_s: float = 180
    """Outlasts an inter-track gap and a side flip without a sleep/wake cycle."""
    unidentified_grace_s: float = 60
    side_ending_grace_s: float = 25
    """A run-out takes about twelve seconds to settle to idle, and the playback ending
    that fills the end-of-side screen in arrives only then."""
    end_of_side_hold_s: float = 120
    cover_wait_s: float = 30
    """How long the first rotation after a start waits for the suggested record's cover
    to be fetched, so the panel opens on it rather than redrawing for it seconds
    later."""
    idle_interval_s: float = 3 * 3600
    """How long an end of record or an idle screen stands before the idle rotation moves
    on."""
    anti_burn_in_s: float = 12 * 3600
    """The manual asks for a refresh at least every 24 h against burn-in."""
    min_progress_refresh_s: float
    """The shortest interval between bar advances. Zero stops the bar advancing."""
    retry_after_failure_s: float = 60
    """How long a draw that failed waits before the panel is tried again. A timer that
    stays due after a failed draw would otherwise be retried every turn."""


@dataclass(frozen=True)
class Awake:
    since: float
    """When the panel was last drawn, or woken by a draw that failed."""


@dataclass(frozen=True)
class Asleep:
    """Only a sleep puts the panel here. A draw that fails may have powered it."""


Power = Awake | Asleep


@dataclass(frozen=True)
class SkippedRefresh:
    """The screen draws the frame the panel already holds."""


@dataclass(frozen=True)
class PartialRefresh: ...


@dataclass(frozen=True)
class FullRefresh: ...


Refresh = PartialRefresh | FullRefresh | SkippedRefresh


@dataclass(frozen=True)
class DrawJob:
    screen: Drawable
    cause: str
    force: bool = False
    ticks: bool = False
    """Not derived from ``cause``, which is a journal label free to be reworded."""


@dataclass(frozen=True)
class SleepJob: ...


@dataclass(frozen=True)
class IdleJob:
    """Draw the idle rotation's next screen, which only the sink can build."""


@dataclass(frozen=True)
class PanelTimer:
    at: float
    job: DrawJob | SleepJob | IdleJob


@dataclass(frozen=True)
class PanelState:
    painted: Timed[Drawable] | None = None
    """What the panel holds. Not every arrival is drawn (a gap is held through, an
    unidentified track deferred), so the anti-burn-in refresh and the standing hold
    read this, never ``current``."""
    current: Timed[Screen] | None = None
    """The latest arrival, which the bar advances from."""
    deferred: Timed[StatusScreen] | None = None
    """A hold's fallback, drawn after a grace unless something completes it."""
    partials: int = 0
    power: Power = Awake(0.0)
    ticked_at: float | None = None
    """Moves on every tick, drawn or not, or a tick that changed nothing visible would
    leave the worker turning without pause."""
    failed_at: float | None = None
    """When the last draw failed, None once one has succeeded. Every timed draw waits a
    retry interval past it."""
    idle_resumes_at: float | None = None
    """Where the night holds the idle rotation, when it may move on. A paint clears
    it."""
    rotation_due_at: float | None = None
    """A rotation asked for outside the screens' own timers, as at startup or when a
    cover arrives. A paint or an event clears it."""

    def arrived(self, screen: Screen, at: float) -> PanelState:
        """An event takes over from a rotation asked for before it."""
        return replace(self, current=Timed(screen, at), rotation_due_at=None)

    def deferring(self, fallback: StatusScreen, at: float) -> PanelState:
        return replace(self, deferred=Timed(fallback, at))

    def ticked(self, at: float) -> PanelState:
        return replace(self, ticked_at=at)

    def after_paint(self, screen: Drawable, at: float, *, in_part: bool) -> PanelState:
        return replace(
            self,
            painted=Timed(screen, at),
            power=Awake(at),
            deferred=None,
            partials=self.partials + 1 if in_part else 0,
            failed_at=None,
            idle_resumes_at=None,
            rotation_due_at=None,
        )

    def after_failure(self, at: float) -> PanelState:
        # An awake panel keeps the sleep it had, or every retry would push it
        # back a grace and the panel would never sleep while failing.
        power = self.power if isinstance(self.power, Awake) else Awake(at)
        return replace(self, failed_at=at, power=power)

    @property
    def failing(self) -> bool:
        return self.failed_at is not None

    def after_skip(self) -> PanelState:
        # An unchanged arrival is still what the hold waited for.
        return replace(self, deferred=None)

    def idle_held_until(self, at: float) -> PanelState:
        return replace(self, idle_resumes_at=at)

    def rotating_at(self, at: float | None) -> PanelState:
        return replace(self, rotation_due_at=at)

    def after_cover_fetch(self, at: float, *, kept: bool) -> PanelState:
        """A rotation waiting on the fetch moves now, and so does one showing
        a screen other than the cover that was kept."""
        painted = self.painted
        lacks_the_cover = painted is not None and isinstance(
            painted.screen, ListeningScreen | BlankScreen
        )
        if self.rotation_due_at is not None or (kept and lacks_the_cover):
            return self.rotating_at(at)
        return self

    def after_sleep(self) -> PanelState:
        return replace(self, power=Asleep())

    @property
    def asleep(self) -> bool:
        return isinstance(self.power, Asleep)

    def bar_completion(self) -> CardScreen | None:
        """The held card with its bar run out, where the bar is near the end.

        The playhead stops where the gap began, seconds short of the listed
        duration, so the bar would read unfinished until the next
        identification. Further back, the card's track may be the one that
        just resumed.
        """
        card_screen = self.showing
        if not isinstance(card_screen, CardScreen) or card_screen.progress is None:
            return None
        progress = card_screen.progress
        if progress.elapsed_ms >= progress.duration_ms:
            return None
        if progress.elapsed_ms < progress.duration_ms * _BAR_DONE_FRACTION:
            return None
        return replace(card_screen, progress=progress.completed())

    def refresh_for(
        self,
        screen: Drawable,
        now: float,
        *,
        force: bool,
        bar_px: int,
        policy: RefreshPolicy,
    ) -> Refresh:
        """``bar_px`` is the width the frame draws the bar across."""
        if force:
            return FullRefresh()
        painted = self.painted
        if painted is not None and _signature(screen, bar_px) == _signature(
            painted.screen, bar_px
        ):
            return SkippedRefresh()
        if (
            # Sleep loses the base image, so the panel would draw in full
            # anyway. Asking for what it will do keeps the journal accurate.
            not self.asleep
            and painted is not None
            and _content_key(screen) == _content_key(painted.screen)
            and _bar_grew(screen, painted.screen)
            and self.partials < policy.max_partials
        ):
            return PartialRefresh()
        return FullRefresh()

    def standing(self, now: float, policy: RefreshPolicy) -> bool:
        """Whether the panel holds a screen that asks to be read, which the idle
        rotation leaves up until its time is out."""
        until = self.standing_until(policy)
        return until is not None and now < until

    def due(self, now: float, *, policy: RefreshPolicy) -> PanelTimer | None:
        return next(
            (timer for timer in self.timers(now, policy=policy) if timer.at <= now),
            None,
        )

    def timers(self, now: float, *, policy: RefreshPolicy) -> list[PanelTimer]:
        """In precedence order. The same list gives the turn its job and the
        worker its wake interval, so the two cannot disagree. After a failed
        draw, no draw is due until the retry interval has passed."""
        timers = self._timers(now, policy)
        if self.failed_at is None:
            return timers
        retry_at = self.failed_at + policy.retry_after_failure_s
        return [
            timer
            if isinstance(timer.job, SleepJob)
            else replace(timer, at=max(timer.at, retry_at))
            for timer in timers
        ]

    def _timers(self, now: float, policy: RefreshPolicy) -> list[PanelTimer]:
        timers: list[PanelTimer] = []
        if (deferred := self.deferred) is not None:
            timers.append(
                PanelTimer(
                    at=deferred.at + _grace_s(policy, deferred.screen),
                    job=DrawJob(deferred.screen, cause="grace"),
                )
            )
        if (idle_at := self._idle_at(policy)) is not None:
            timers.append(PanelTimer(at=idle_at, job=IdleJob()))
        if (tick_timer := self._progress_tick(now, policy)) is not None:
            timers.append(tick_timer)
        match self.power:
            case Asleep():
                # The refresh wakes the panel, and the grace below sleeps it
                # again. A blank is what the manual says to leave an unused
                # panel on, and white holds no image to burn in.
                if (painted := self.painted) is not None and not isinstance(
                    painted.screen, BlankScreen
                ):
                    timers.append(
                        PanelTimer(
                            at=painted.at + policy.anti_burn_in_s,
                            job=DrawJob(
                                painted.screen, cause="anti_burn_in", force=True
                            ),
                        )
                    )
            case Awake():
                timers.append(PanelTimer(at=self._sleeps_at(policy), job=SleepJob()))
        return timers

    def _sleeps_at(self, policy: RefreshPolicy) -> float:
        return (
            self.power.since + policy.sleep_grace_s
            if isinstance(self.power, Awake)
            else inf
        )

    def standing_until(self, policy: RefreshPolicy) -> float | None:
        """When the panel may let go of a screen that asks to be read, the end
        of a side or of a record. None for any other screen."""
        painted = self.painted
        if painted is None:
            return None
        if is_end_of_record(painted.screen):
            return painted.at + policy.idle_interval_s
        if is_end_of_side(painted.screen):
            return painted.at + policy.end_of_side_hold_s
        return None

    def _idle_at(self, policy: RefreshPolicy) -> float | None:
        at = self.rotation_due_at
        if at is None and (painted := self.painted) is not None:
            at = self.standing_until(policy)
            if at is None and is_idle(painted.screen):
                at = painted.at + policy.idle_interval_s
        if at is None:
            return None
        return at if self.idle_resumes_at is None else max(at, self.idle_resumes_at)

    def _progress_tick(self, now: float, policy: RefreshPolicy) -> PanelTimer | None:
        current = self.current
        if current is None or not bar_advancing(
            policy=policy, showing=current.screen, painted=self.showing
        ):
            return None
        card_screen = current.screen
        if not isinstance(card_screen, CardScreen) or card_screen.progress is None:
            return None
        at = self._tick_at(Timed(card_screen, current.at), policy)
        elapsed_ms = int((max(now, at) - current.at) * 1000)
        ticked_card_screen = replace(
            card_screen, progress=card_screen.progress.advanced_by(elapsed_ms)
        )
        return PanelTimer(
            at=at, job=DrawJob(ticked_card_screen, cause="tick", ticks=True)
        )

    def _tick_at(self, current: Timed[CardScreen], policy: RefreshPolicy) -> float:
        since = max(
            current.at,
            self.painted.at if self.painted is not None else current.at,
            self.ticked_at if self.ticked_at is not None else current.at,
        )
        interval = bar_interval_s(
            policy=policy,
            showing=current.screen,
            elapsed_s=since - current.at,
            partials=self.partials,
        )
        at = since + interval
        if (sleeps_at := self._sleeps_at(policy)) > since:
            # A tick after the sleep would wake the panel with a full refresh.
            # Listed first, a tick at the same moment as the sleep wins.
            at = min(at, sleeps_at)
        return at

    @property
    def showing(self) -> Drawable | None:
        return self.painted.screen if self.painted is not None else None


_BAR_DONE_FRACTION = 0.95
"""The playhead's own bar for counting a track over once music resumes."""


def _signature(screen: Screen, bar_px: int) -> tuple[Screen, int | None]:
    """Equal for two screens that draw the same frame across a bar ``bar_px``
    wide."""
    progress = bar(screen)
    return (_content_key(screen), progress.filled(bar_px) if progress else None)


def _content_key(screen: Screen) -> Screen:
    progress = bar(screen)
    if progress is None:
        return screen
    return replace(screen, progress=replace(progress, elapsed_ms=0))


def _bar_grew(screen: Drawable, shown_screen: Drawable) -> bool:
    progress, shown_progress = bar(screen), bar(shown_screen)
    if progress is None or shown_progress is None:
        return False
    return progress.elapsed_ms >= shown_progress.elapsed_ms


def _grace_s(policy: RefreshPolicy, screen: StatusScreen) -> float:
    if is_end_of_side(screen):
        return policy.side_ending_grace_s
    return policy.unidentified_grace_s


def bar_advancing(
    *, policy: RefreshPolicy, showing: Screen, painted: Drawable | None
) -> bool:
    if policy.min_progress_refresh_s <= 0:
        return False
    progress = bar(showing)
    if progress is None:
        return False
    drawn_progress = bar(painted) if painted is not None else None
    return drawn_progress is None or drawn_progress.elapsed_ms < progress.duration_ms


def bar_interval_s(
    *,
    policy: RefreshPolicy,
    showing: Screen,
    elapsed_s: float,
    partials: int,
) -> float:
    """The configured cadence, stretched so the rest of the track fits the
    partials left before a full refresh would flash mid-track."""
    configured = policy.min_progress_refresh_s
    remaining_s = _bar_remaining_s(showing, elapsed_s)
    if remaining_s is None:
        return configured
    # One partial is held back for the completion at the track's end.
    budget = max(1, policy.max_partials - partials - 1)
    return max(configured, remaining_s / budget)


def _bar_remaining_s(showing: Screen, elapsed_s: float) -> float | None:
    progress = bar(showing)
    if progress is None:
        return None
    elapsed_ms = progress.elapsed_ms + elapsed_s * 1000
    return max(0.0, (progress.duration_ms - elapsed_ms) / 1000)
