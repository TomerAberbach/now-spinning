from __future__ import annotations

from .fact import (
    MIN_SHELF,
    Context,
    Group,
    Shape,
    clock,
    length,
    possessive,
    sides_of,
)
from .titles import shared_with_shelf


def longest_side(context: Context) -> str | None:
    if len(context.shelf) < MIN_SHELF:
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
    if len(context.shelf) < MIN_SHELF:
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
    found = shared_with_shelf(context.played, context.others)
    if found is None:
        return None
    track, release = found
    return f'"{track.title}" is also on {possessive(release.artist)} "{release.title}"'


_WRITING = frozenset(
    {"Written-By", "Songwriter", "Words By", "Music By", "Composed By"}
)


def one_writer(context: Context) -> str | None:
    wrote: set[str] | None = None
    for track in context.played:
        writers = {c.name for c in track.credits if c.role in _WRITING}
        if not writers:
            return None
        wrote = writers if wrote is None else wrote & writers
    if not wrote or len(context.played) < 2:
        return None
    # Several people on every track is a writing partnership, and naming one
    # of them credits the wrong half.
    return (
        f"{next(iter(wrote))} wrote every track on that side"
        if len(wrote) == 1
        else None
    )


def side_scoped_player(context: Context) -> str | None:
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
        # With nobody credited on the other sides, "on that side alone" is a
        # statement about the tracklist rather than the player.
        return None
    only_here = sorted(here - elsewhere_names)
    return f"{only_here[0]} played on that side alone" if only_here else None


def uncredited(context: Context) -> str | None:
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
