"""Facts about the side that just played.

A listener has just heard this side, so most of what is true about it is
not worth saying. What survives is what hearing it could not tell them:
where it stands against the rest of the shelf, where else one of its songs
turns up, and who is on it that the sleeve does not say.
"""

from __future__ import annotations

from .fact import Context, Group, Shape, clock, length, possessive, sides_of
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
    return f'"{track.title}" is also on {possessive(release.artist)} "{release.title}"'


# Roles that name writing rather than playing. A record where one person
# wrote every track on a side is worth saying; one where the same person
# played on every track is the band.
_WRITING = frozenset(
    {"Written-By", "Songwriter", "Words By", "Music By", "Composed By"}
)


def one_writer(context: Context) -> str | None:
    """A4. One person wrote every track on the side just played."""
    wrote: set[str] | None = None
    for track in context.played:
        writers = {c.name for c in track.credits if c.role in _WRITING}
        if not writers:
            return None
        wrote = writers if wrote is None else wrote & writers
    if not wrote or len(context.played) < 2:
        return None
    # Several people credited on every track is a writing partnership, and
    # naming one of them credits the wrong half of it.
    return (
        f"{next(iter(wrote))} wrote every track on that side"
        if len(wrote) == 1
        else None
    )


def side_scoped_player(context: Context) -> str | None:
    """A5. Someone who played on that side and on no other."""
    here = {
        c.name
        for track in context.played
        for c in track.credits
        if c.role not in _WRITING
    }
    played_side = {track.index for track in context.played}
    elsewhere_names = {
        c.name
        for track in context.release.tracks
        if track.index not in played_side
        for c in track.credits
        if c.role not in _WRITING
    }
    if not elsewhere_names:
        # Nobody is credited anywhere else, so "on that side alone" is a
        # statement about the tracklist rather than about the player.
        return None
    only_here = sorted(here - elsewhere_names)
    return f"{only_here[0]} played on that side alone" if only_here else None


def uncredited(context: Context) -> str | None:
    """A6. Someone who played on the side and is not named on the sleeve."""
    for track in context.played:
        for credit in track.credits:
            if credit.uncredited:
                return (
                    f"{credit.name} plays {credit.role.lower()} on "
                    f'"{track.title}", uncredited on the sleeve'
                )
    return None


SHAPES = (
    Shape("longest_side", Group.PLAYED, rarity=0.99, find=longest_side),
    Shape("longest_track", Group.PLAYED, rarity=0.99, find=longest_track),
    Shape("shared_title", Group.PLAYED, rarity=0.91, find=shared_title),
    Shape("one_writer", Group.PLAYED, rarity=0.97, find=one_writer),
    Shape("side_scoped_player", Group.PLAYED, rarity=0.86, find=side_scoped_player),
    Shape("uncredited", Group.PLAYED, rarity=0.98, find=uncredited),
)
