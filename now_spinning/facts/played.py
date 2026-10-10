from __future__ import annotations

from ..playback import clock_text
from .fact import (
    MIN_COLLECTION,
    FactContext,
    FactGroup,
    FactShape,
    length,
    possessive,
    sides_of,
)
from .titles import shared_with_collection


def longest_side(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    played = length(context.played)
    if played is None:
        return None
    for release in context.releases:
        for side, tracks in sides_of(release):
            if (
                release.discogs_id == context.release.discogs_id
                and side == context.side
            ):
                continue
            other = length(tracks)
            if other is not None and other >= played:
                return None
    return "You just heard the longest side in the collection"


def longest_track(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    timed = [track for track in context.played if track.duration_ms is not None]
    if not timed:
        return None
    longest_played_track = max(timed, key=lambda track: track.duration_ms or 0)
    longest_ms = longest_played_track.duration_ms or 0
    for release in context.releases:
        for track in release.tracks:
            if track.duration_ms is None:
                continue
            same_track = (
                release.discogs_id == context.release.discogs_id
                and track.index == longest_played_track.index
            )
            if not same_track and track.duration_ms >= longest_ms:
                return None
    return (
        f'"{longest_played_track.title}" is the longest track in the collection, '
        f"at {clock_text(longest_ms)}"
    )


def shared_title(context: FactContext) -> str | None:
    found = shared_with_collection(context.played, context.others)
    if found is None:
        return None
    track, release = found
    return f'"{track.title}" is also on {possessive(release.artist)} "{release.title}"'


def one_writer(context: FactContext) -> str | None:
    wrote: set[str] | None = None
    for track in context.played:
        writers = {credit.name for credit in track.credits if credit.role in _WRITING}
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


def side_scoped_player(context: FactContext) -> str | None:
    names_here = {
        credit.name
        for track in context.played
        for credit in track.credits
        if credit.role not in _WRITING
    }
    played_side = {track.index for track in context.played}
    elsewhere_names = {
        credit.name
        for track in context.release.tracks
        if track.index not in played_side
        for credit in track.credits
        if credit.role not in _WRITING
    }
    if not elsewhere_names:
        # With nobody credited on the other sides, "only that side" is a
        # statement about the tracklist rather than the player.
        return None
    only_here = sorted(names_here - elsewhere_names)
    return f"Only that side credits {only_here[0]}" if only_here else None


_WRITING = frozenset(
    {"Written-By", "Songwriter", "Words By", "Music By", "Composed By"}
)


def uncredited(context: FactContext) -> str | None:
    for track in context.played:
        for credit in track.credits:
            if credit.uncredited:
                return (
                    f"{credit.name} plays {credit.role.lower()} on "
                    f'"{track.title}", uncredited on the sleeve'
                )
    return None


SHAPES = (
    FactShape("longest_side", FactGroup.PLAYED, rarity=0.99, find=longest_side),
    FactShape("longest_track", FactGroup.PLAYED, rarity=0.99, find=longest_track),
    FactShape("shared_title", FactGroup.PLAYED, rarity=0.91, find=shared_title),
    FactShape("one_writer", FactGroup.PLAYED, rarity=0.97, find=one_writer),
    FactShape(
        "side_scoped_player", FactGroup.PLAYED, rarity=0.86, find=side_scoped_player
    ),
    FactShape("uncredited", FactGroup.PLAYED, rarity=0.98, find=uncredited),
)
