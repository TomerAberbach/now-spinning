from __future__ import annotations

import math
from datetime import datetime

from .fact import DAYS_PER_MONTH, FactContext, FactGroup, FactShape


def play_count(context: FactContext) -> str | None:
    release_plays = context.in_window()
    window = context.window
    if release_plays is None or window is None or release_plays.plays < _MIN_PLAYS:
        return None
    return f"Played {_times(release_plays.plays)} since {window}"


def return_after_a_wait(context: FactContext) -> str | None:
    """The play that just ended is not in the history while the side is being
    spoken about, and the plays of earlier sides tonight are cut, so the wait
    just closed runs from the last play in the window to ``now``."""
    release_plays = context.in_window()
    now = context.now
    if release_plays is None or release_plays.plays == 0:
        return None
    last = release_plays.last_at
    if (now - last).days < _MIN_WAIT_DAYS:
        return None
    return (
        f"Back on after {_months(last, now)} months; last played {context.month(last)}"
    )


def longest_wait(context: FactContext) -> str | None:
    release_plays = context.in_window()
    window = context.window
    if release_plays is None or window is None or release_plays.plays < 2:
        return None
    earlier_waits = [
        (later - earlier).days
        for earlier, later in zip(release_plays.at, release_plays.at[1:], strict=False)
    ]
    just_closed = (context.now - release_plays.last_at).days
    if just_closed <= max(earlier_waits) or just_closed < _MIN_WAIT_DAYS:
        return None
    return f"Its longest wait between plays since {window}"


def time_of_day(context: FactContext) -> str | None:
    release_plays = context.in_window()
    window = context.window
    if (
        release_plays is None
        or window is None
        or release_plays.plays < _MIN_TIME_OF_DAY_PLAYS
    ):
        return None
    mornings = sum(1 for at in release_plays.at if context.local(at).hour < 12)
    for count, half in (
        (mornings, "before noon"),
        (release_plays.plays - mornings, "after noon"),
    ):
        if count / release_plays.plays >= _MIN_HALF_SHARE:
            return (
                f"{count} of its {release_plays.plays} plays since {window} "
                f"started {half}"
            )
    return None


def most_played(context: FactContext) -> str | None:
    window = context.window
    release_plays = context.in_window()
    if window is None or release_plays is None or release_plays.plays < _MIN_PLAYS:
        return None
    others = [
        other_release_plays.plays for other_release_plays in context.others_in_window()
    ]
    if not others or release_plays.plays <= max(others):
        return None
    return f"Your most played record since {window}"


def milestone(context: FactContext) -> str | None:
    window = context.window
    if window is None:
        return None
    # The side that just ended is written after the fact is chosen, so it is
    # counted here.
    sides = context.sides_in_window + 1
    if sides % _MILESTONE_EVERY:
        return None
    return f"The {sides}th side on the turntable since {window}"


def tenure(context: FactContext) -> str | None:
    release_plays = context.in_window()
    window = context.window
    added_at = context.release.added_at
    if release_plays is None or window is None or added_at is None:
        return None
    if added_at >= window.began_at:
        return None
    return (
        f"In the collection since {context.month(added_at)}. "
        f"Played {_times(release_plays.plays)} since {window}"
    )


SHAPES = (
    FactShape("play_count", FactGroup.HISTORY, rarity=0.7, find=play_count),
    FactShape(
        "return_after_a_wait", FactGroup.HISTORY, rarity=0.85, find=return_after_a_wait
    ),
    FactShape("longest_wait", FactGroup.HISTORY, rarity=0.9, find=longest_wait),
    FactShape("time_of_day", FactGroup.HISTORY, rarity=0.88, find=time_of_day),
    FactShape("most_played", FactGroup.HISTORY, rarity=0.98, find=most_played),
    FactShape("milestone", FactGroup.HISTORY, rarity=0.5, find=milestone),
    FactShape("tenure", FactGroup.HISTORY, rarity=0.8, find=tenure),
)
"""The rarities are estimates: no history with months in it has been measured yet."""


def _months(earlier: datetime, later: datetime) -> int:
    return int((later - earlier).days / DAYS_PER_MONTH)


_MIN_WAIT_DAYS = math.ceil(3 * DAYS_PER_MONTH)
"""Rounded up, so the shortest wait told reads as 3 months."""

_MIN_TIME_OF_DAY_PLAYS = 4
_MIN_HALF_SHARE = 0.8
_MIN_PLAYS = 3
_MILESTONE_EVERY = 10


def _times(count: int) -> str:
    if count == 1:
        return "once"
    if count == 2:
        return "twice"
    return f"{count} times"
