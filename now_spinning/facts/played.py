"""Facts about the side that just played.

A listener has just heard this side, so most of what is true about it is
not worth saying. What survives is what hearing it could not tell them:
where it stands against the rest of the shelf, and where else one of its
songs turns up.
"""

from __future__ import annotations

from .fact import Context, Group, Shape, clock, length, sides_of
from .titles import elsewhere

# Below this many records, a superlative about the shelf is a superlative
# about almost nothing, and reads as one.
_MIN_SHELF = 10


def longest_side(context: Context) -> str | None:
    """A2. The side just played is the longest side on the shelf."""
    if len(context.shelf) < _MIN_SHELF:
        return None
    played = length(context.played)
    if played is None:
        return None
    for release in context.shelf:
        for side, tracks in sides_of(release):
            if (
                release.discogs_id == context.release.discogs_id
                and side == context.side
            ):
                continue
            other = length(tracks)
            if other is not None and other >= played:
                return None
    return "You just heard the longest side on the shelf"


def longest_track(context: Context) -> str | None:
    """A8. A track on the side just played is the longest on the shelf."""
    if len(context.shelf) < _MIN_SHELF:
        return None
    timed = [t for t in context.played if t.duration_ms is not None]
    if not timed:
        return None
    here = max(timed, key=lambda t: t.duration_ms or 0)
    longest = here.duration_ms or 0
    for release in context.shelf:
        for track in release.tracks:
            if track.duration_ms is None:
                continue
            same_track = (
                release.discogs_id == context.release.discogs_id
                and track.index == here.index
            )
            if not same_track and track.duration_ms >= longest:
                return None
    return f'"{here.title}" is the longest track on the shelf, at {clock(longest)}'


def shared_title(context: Context) -> str | None:
    """A3. A song from the side just played is on another record here."""
    found = elsewhere(context.played, context.others)
    if found is None:
        return None
    track, release = found
    return f'"{track.title}" is also on {release.artist}\'s "{release.title}"'


SHAPES = (
    Shape("longest_side", Group.PLAYED, rarity=0.99, find=longest_side),
    Shape("longest_track", Group.PLAYED, rarity=0.99, find=longest_track),
    Shape("shared_title", Group.PLAYED, rarity=0.91, find=shared_title),
)
