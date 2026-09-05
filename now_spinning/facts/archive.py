"""Facts from the listening history.

Everything here is bounded by when the history began. A record with no
listen in it was not played for the first time tonight: it was played at
some unknown moment before anything was watching, which the archive cannot
tell from never. So no shape here says never, ever, first or yet, and every
count and every gap names the window it was measured over.

That makes this the group with the least to say on a fresh install and the
most to say on an old one, which is the right way round: the display gets
more personal the longer it runs, and needs no release to do it.

The rarities these shapes declare are estimates rather than measurements.
Every other group was measured against a real shelf with
``scripts/facts.py --rates``; this one has no real archive to measure
against yet, and the same command over a history with months in it is what
should replace them.
"""

from __future__ import annotations

from datetime import datetime

from ..notify.history import Played
from .fact import DAYS_PER_MONTH, Context, Group, Shape

_MIN_PLAYBACKS = 3
_MIN_GAP_DAYS = 90
_MIN_TIME_OF_DAY_PLAYBACKS = 4
# What share of a record's plays have to fall in one half of the day before
# the half is worth naming.
_LOPSIDED = 0.8
# Sides between milestones. Often enough to turn up, rare enough that the
# ranking has to hold it back rather than the counter doing it.
_MILESTONE_EVERY = 10


def _months(earlier: datetime, later: datetime) -> int:
    return int((later - earlier).days / DAYS_PER_MONTH)


def _played(context: Context) -> Played | None:
    return context.watched()


def _times(count: int) -> str:
    if count == 1:
        return "once"
    if count == 2:
        return "twice"
    return f"{count} times"


def play_count(context: Context) -> str | None:
    """E1. How often it has gone on since the archive started watching."""
    played = _played(context)
    window = context.window
    if played is None or window is None or played.plays < _MIN_PLAYBACKS:
        return None
    return f"Played {_times(played.plays)} since {window}"


def return_after_a_gap(context: Context) -> str | None:
    """E2. It has been a while, measured between two watched plays."""
    played = _played(context)
    if played is None or played.plays < 2:
        return None
    months = _months(played.at[-2], played.at[-1])
    if months < _MIN_GAP_DAYS / DAYS_PER_MONTH:
        return None
    return f"First time in {months} months"


def longest_gap(context: Context) -> str | None:
    """E3. The longest it has sat unplayed inside the window."""
    played = _played(context)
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


def time_of_day(context: Context) -> str | None:
    """E4. Its plays fall mostly in one half of the day.

    Noon is the listener's, so each play is read on the clock in the room
    rather than on the one the history stamps it with.
    """
    played = _played(context)
    if played is None or played.plays < _MIN_TIME_OF_DAY_PLAYBACKS:
        return None
    mornings = sum(1 for at in played.at if context.local(at).hour < 12)
    for count, half in (
        (mornings, "before noon"),
        (played.plays - mornings, "after noon"),
    ):
        if count / played.plays >= _LOPSIDED:
            return f"{count} of its {played.plays} recorded plays started {half}"
    return None


def most_played(context: Context) -> str | None:
    """E6. Nothing on the shelf has gone on more often in the window."""
    window = context.window
    played = _played(context)
    if window is None or played is None or played.plays < _MIN_PLAYBACKS:
        return None
    others = [
        other.plays
        for release_id, other in context.history.records.items()
        if release_id != context.release.discogs_id
    ]
    if not others or played.plays <= max(others):
        return None
    return f"Your most played record since {window}"


def milestone(context: Context) -> str | None:
    """E7. A round number of sides, counted from what was watched.

    Honest by construction: it counts what the archive saw, which is what
    the sentence claims.
    """
    sides = sum(
        len(moments)
        for played in context.history.records.values()
        for moments in played.sides.values()
    )
    if sides == 0 or sides % _MILESTONE_EVERY:
        return None
    return f"The {sides}th side this turntable has played"


def tenure(context: Context) -> str | None:
    """E8. How long it has been owned, and how often it has gone on.

    Two dates for two windows, so the count implies nothing about the years
    between them.
    """
    played = _played(context)
    window = context.window
    added = context.release.date_added
    if played is None or window is None or added is None:
        return None
    try:
        owned = datetime.fromisoformat(added)
    except ValueError:
        return None
    if context.history.began_at is None or owned >= context.history.began_at:
        return None
    return (
        f"On the shelf since {owned.strftime('%B %Y')}. "
        f"Played {_times(played.plays)} since {window}"
    )


SHAPES = (
    Shape("play_count", Group.ARCHIVE, rarity=0.7, find=play_count),
    Shape("return_after_a_gap", Group.ARCHIVE, rarity=0.85, find=return_after_a_gap),
    Shape("longest_gap", Group.ARCHIVE, rarity=0.9, find=longest_gap),
    Shape("time_of_day", Group.ARCHIVE, rarity=0.88, find=time_of_day),
    Shape("most_played", Group.ARCHIVE, rarity=0.98, find=most_played),
    Shape("milestone", Group.ARCHIVE, rarity=0.5, find=milestone),
    Shape("tenure", Group.ARCHIVE, rarity=0.8, find=tenure),
)
