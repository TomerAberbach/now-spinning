from __future__ import annotations

from datetime import datetime

from .fact import DAYS_PER_MONTH, FactContext, FactGroup, FactShape

_MIN_PLAYBACKS = 3
_MIN_GAP_DAYS = 90
_MIN_TIME_OF_DAY_PLAYBACKS = 4
_MIN_HALF_SHARE = 0.8
_MILESTONE_EVERY = 10


def _months(earlier: datetime, later: datetime) -> int:
    return int((later - earlier).days / DAYS_PER_MONTH)


def _times(count: int) -> str:
    if count == 1:
        return "once"
    if count == 2:
        return "twice"
    return f"{count} times"


def play_count(context: FactContext) -> str | None:
    played = context.watched()
    window = context.window
    if played is None or window is None or played.plays < _MIN_PLAYBACKS:
        return None
    return f"ReleasePlays {_times(played.plays)} since {window}"


def return_after_a_gap(context: FactContext) -> str | None:
    played = context.watched()
    if played is None or played.plays < 2:
        return None
    earlier, later = played.at[-2], played.at[-1]
    if (later - earlier).days < _MIN_GAP_DAYS:
        return None
    return f"First time in {_months(earlier, later)} months"


def longest_gap(context: FactContext) -> str | None:
    played = context.watched()
    window = context.window
    if played is None or window is None or played.plays < _MIN_PLAYBACKS:
        return None
    gaps = [
        (later - earlier).days
        for earlier, later in zip(played.at, played.at[1:], strict=False)
    ]
    if gaps[-1] < max(gaps[:-1], default=0) or gaps[-1] < _MIN_GAP_DAYS:
        return None
    return f"The longest this has sat unplayed since {window}"


def time_of_day(context: FactContext) -> str | None:
    played = context.watched()
    if played is None or played.plays < _MIN_TIME_OF_DAY_PLAYBACKS:
        return None
    mornings = sum(1 for at in played.at if context.local(at).hour < 12)
    for count, half in (
        (mornings, "before noon"),
        (played.plays - mornings, "after noon"),
    ):
        if count / played.plays >= _MIN_HALF_SHARE:
            return f"{count} of its {played.plays} recorded plays started {half}"
    return None


def most_played(context: FactContext) -> str | None:
    window = context.window
    played = context.watched()
    if window is None or played is None or played.plays < _MIN_PLAYBACKS:
        return None
    others = [other.plays for other in context.watched_elsewhere()]
    if not others or played.plays <= max(others):
        return None
    return f"Your most played record since {window}"


def milestone(context: FactContext) -> str | None:
    sides = context.sides_watched
    if sides == 0 or sides % _MILESTONE_EVERY:
        return None
    return f"The {sides}th side this turntable has played"


def tenure(context: FactContext) -> str | None:
    played = context.watched()
    window = context.window
    owned = context.release.added_at
    if played is None or window is None or owned is None:
        return None
    if context.began_at is None or owned >= context.began_at:
        return None
    return (
        f"On the shelf since {owned.strftime('%B %Y')}. "
        f"ReleasePlays {_times(played.plays)} since {window}"
    )


# The rarities are estimates: no archive with months in it has been measured
# yet.
SHAPES = (
    FactShape("play_count", FactGroup.HISTORY, rarity=0.7, find=play_count),
    FactShape(
        "return_after_a_gap", FactGroup.HISTORY, rarity=0.85, find=return_after_a_gap
    ),
    FactShape("longest_gap", FactGroup.HISTORY, rarity=0.9, find=longest_gap),
    FactShape("time_of_day", FactGroup.HISTORY, rarity=0.88, find=time_of_day),
    FactShape("most_played", FactGroup.HISTORY, rarity=0.98, find=most_played),
    FactShape("milestone", FactGroup.HISTORY, rarity=0.5, find=milestone),
    FactShape("tenure", FactGroup.HISTORY, rarity=0.8, find=tenure),
)
