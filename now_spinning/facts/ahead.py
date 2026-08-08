"""Facts about the side ahead.

A side ending mid-record is the moment before someone decides whether to
flip, so what is coming is worth more here than what is past. Every shape
names the side it is talking about, because the next side in tracklist
order is not always the one on the other face: a double LP runs A and D on
one record and B and C on the other.
"""

from __future__ import annotations

from .fact import Context, Group, Shape, clock, length
from .titles import elsewhere, repeats_within, same

# Below this a track is not long enough for its length to be the news.
_LONG_TRACK_MS = 6 * 60 * 1000
# Below this two sides are near enough the same length to say nothing.
_SIDE_DIFFERENCE_MS = 3 * 60 * 1000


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
    found = elsewhere(context.later, context.others)
    if found is None:
        return None
    track, release = found
    return (
        f'"{track.title}" is on side {track.side} '
        f'and on {release.artist}\'s "{release.title}"'
    )


SHAPES = (
    Shape("reprise_ahead", Group.AHEAD, rarity=0.94, find=reprise_ahead),
    Shape("guest_ahead", Group.AHEAD, rarity=0.98, find=guest_ahead),
    Shape("long_track_ahead", Group.AHEAD, rarity=0.91, find=long_track_ahead),
    Shape("side_shape_ahead", Group.AHEAD, rarity=0.89, find=side_shape_ahead),
    Shape("shared_title_ahead", Group.AHEAD, rarity=0.91, find=shared_title_ahead),
)
