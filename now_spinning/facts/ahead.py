"""Facts about the side ahead.

A side ending mid-record is the moment before someone decides whether to
flip, so what is coming is worth more here than what is past. Every shape
names the side it is talking about, because the next side in tracklist
order is not always the one on the other face: a double LP runs A and D on
one record and B and C on the other.
"""

from __future__ import annotations

from datetime import datetime

from .fact import DAYS_PER_MONTH, Context, Group, Shape, clock, length, possessive
from .titles import repeats_within, same, shared_with_shelf

# Below this a track is not long enough for its length to be the news.
_LONG_TRACK_MS = 6 * 60 * 1000
# Below this two sides are near enough the same length to say nothing.
_SIDE_DIFFERENCE_MS = 3 * 60 * 1000


# How long the side ahead has to have sat before its absence is the news.
_COLD_MONTHS = 3
# How many times over the side ahead's count this side's has to be before
# the difference is worth naming, and how many plays the favoured side needs
# before the ratio means anything. Two against one clears the ratio and is a
# coin landing the same way twice.
_MIN_PLAY_RATIO = 2
_MIN_SIDE_PLAYBACKS = 3


def _side_history(
    context: Context,
) -> tuple[tuple[datetime, ...], tuple[datetime, ...]] | None:
    """Every moment this side and the one ahead were each seen playing."""
    played = context.watched()
    after = context.next_side
    if played is None or after is None:
        return None
    return played.on_side(context.side), played.on_side(after)


def side_gone_cold(context: Context) -> str | None:
    """B1. The side ahead has not come round in a long time.

    Never "you have never played it": the archive cannot tell a side it has
    not watched from one that has not played, so this says when it last saw
    the side and nothing about before that.
    """
    seen = _side_history(context)
    if seen is None:
        return None
    here, ahead = seen
    if not here or not ahead:
        return None
    months = (here[-1] - ahead[-1]).days / DAYS_PER_MONTH
    if months < _COLD_MONTHS:
        return None
    return f"Side {context.next_side} has not come round since " + ahead[-1].strftime(
        "%B %Y"
    )


def side_imbalance(context: Context) -> str | None:
    """B2. One side of this record goes on far more than the other."""
    seen = _side_history(context)
    window = context.window
    if seen is None or window is None:
        return None
    here, ahead = seen
    if not here or not ahead or len(here) < _MIN_SIDE_PLAYBACKS:
        return None
    if len(here) < _MIN_PLAY_RATIO * len(ahead):
        return None
    return (
        f"Side {context.side} has gone on {len(here)} times to side "
        f"{context.next_side}'s {len(ahead)} since {window}"
    )


def reprise_ahead(context: Context) -> str | None:
    """B4. A song from this side comes back later on the record."""
    for track in context.played:
        if not repeats_within(track.title):
            continue
        for later in context.later:
            if same(track.title, later.title):
                return f'"{track.title}" comes back on side {later.side}'
    return None


def guest_ahead(context: Context) -> str | None:
    """B5. Someone credited on a later side and on none before it."""
    later = {track.index for track in context.later}
    already = {
        name
        for track in context.release.tracks
        if track.index not in later
        for name in track.artists
    }
    for track in context.later:
        for name in track.artists:
            if name not in already:
                return f"{name} turns up on side {track.side}"
    return None


def long_track_ahead(context: Context) -> str | None:
    """B6. The record's longest track is still to come."""
    timed = [t for t in context.release.tracks if t.duration_ms is not None]
    if not timed:
        return None
    longest = max(timed, key=lambda t: t.duration_ms or 0)
    duration = longest.duration_ms or 0
    if duration < _LONG_TRACK_MS:
        return None
    if any(t.duration_ms == duration and t.index != longest.index for t in timed):
        return None
    if longest.index not in {track.index for track in context.later}:
        return None
    return (
        f"Side {longest.side} holds the longest track "
        f"on the record, at {clock(duration)}"
    )


def side_shape_ahead(context: Context) -> str | None:
    """B7. The side ahead is meaningfully longer or shorter than this one."""
    after = context.next_side
    played, ahead = length(context.played), length(context.ahead)
    if after is None or played is None or ahead is None:
        return None
    difference = ahead - played
    if abs(difference) < _SIDE_DIFFERENCE_MS:
        return None
    how = "longer" if difference > 0 else "shorter"
    return f"Side {after} runs {clock(abs(difference))} {how}"


def shared_title_ahead(context: Context) -> str | None:
    """B8. A song still to come is on another record here."""
    found = shared_with_shelf(context.later, context.others)
    if found is None:
        return None
    track, release = found
    return (
        f'"{track.title}" is on side {track.side} '
        f'and on {possessive(release.artist)} "{release.title}"'
    )


SHAPES = (
    Shape("side_gone_cold", Group.AHEAD, rarity=0.9, find=side_gone_cold),
    Shape("side_imbalance", Group.AHEAD, rarity=0.85, find=side_imbalance),
    Shape("reprise_ahead", Group.AHEAD, rarity=0.94, find=reprise_ahead),
    Shape("guest_ahead", Group.AHEAD, rarity=0.98, find=guest_ahead),
    Shape("long_track_ahead", Group.AHEAD, rarity=0.91, find=long_track_ahead),
    Shape("side_shape_ahead", Group.AHEAD, rarity=0.89, find=side_shape_ahead),
    Shape("shared_title_ahead", Group.AHEAD, rarity=0.93, find=shared_title_ahead),
)
