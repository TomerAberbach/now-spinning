from __future__ import annotations

from collections.abc import Iterator

from ..collection.release import Track
from ..playback import clock_text
from .fact import (
    MIN_COLLECTION,
    FactContext,
    FactGroup,
    FactShape,
    named,
)
from .roles import INSTRUMENTS, VOCALS, listed_role
from .titles import shared_with_collection


def longest_side(context: FactContext) -> str | None:
    if context.masters < MIN_COLLECTION:
        return None
    played = context.release.side_duration_ms(context.side)
    if played is None:
        return None
    # A side with a track Discogs leaves untimed may be the longer one.
    for other in _other_side_durations_ms(context):
        if other is None or other >= played:
            return None
    return "You just heard the longest side in the collection"


def longest_track(context: FactContext) -> str | None:
    if context.masters < MIN_COLLECTION:
        return None
    timed = [
        (track, track.duration_ms)
        for track in context.played
        if track.duration_ms is not None
    ]
    if not timed:
        return None
    longest_played_track, longest_ms = max(timed, key=lambda timing: timing[1])
    # An untimed track may be the longer one.
    for track in _other_tracks(context, longest_played_track):
        if track.duration_ms is None or track.duration_ms >= longest_ms:
            return None
    return (
        f'"{longest_played_track.title}" is the longest track in the collection, '
        f"at {clock_text(longest_ms)}"
    )


def _other_side_durations_ms(context: FactContext) -> Iterator[int | None]:
    """Of every side in the collection but the one that played."""
    for release in (context.release, *context.others):
        for side in release.sides:
            if release is not context.release or side != context.side:
                yield release.side_duration_ms(side)


def _other_tracks(context: FactContext, played: Track) -> Iterator[Track]:
    for release in (context.release, *context.others):
        for track in release.tracks:
            if release is not context.release or track.index != played.index:
                yield track


def shared_title(context: FactContext) -> str | None:
    found = shared_with_collection(context.played, context.others)
    if found is None:
        return None
    track, release = found
    return f'"{track.title}" is also on {named(release)}'


def one_writer(context: FactContext) -> str | None:
    wrote: set[str] | None = None
    for track in context.played:
        writers = {person.name for person in track.personnel if person.role in _WRITING}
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
        person.name
        for track in context.played
        for person in track.personnel
        if person.role not in _WRITING
    }
    played_side = {track.index for track in context.played}
    elsewhere_names = {
        person.name
        for track in context.release.tracks
        if track.index not in played_side
        for person in track.personnel
        if person.role not in _WRITING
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
        for person in track.personnel:
            if not person.uncredited:
                continue
            played_or_sung = _played_or_sung(person.role)
            if played_or_sung is not None:
                return (
                    f'{person.name} {played_or_sung} on "{track.title}", '
                    "uncredited on the sleeve"
                )
    return None


def _played_or_sung(role: str) -> str | None:
    """None for a role Discogs lists under neither instruments nor vocals, for
    a group, and for a voice that is not singing."""
    listed = listed_role(role)
    if listed is None:
        return None
    if listed.heading == INSTRUMENTS and listed.name not in _NAMING_NO_INSTRUMENT:
        return f"plays {listed.name.lower()}"
    if listed.heading == VOCALS and (
        listed.name.endswith(("Vocals", "Vocal")) or listed.name in _SUNG
    ):
        return "sings"
    return None


_NAMING_NO_INSTRUMENT = frozenset(
    {
        "Accompanied By",
        "Backing Band",
        "Brass Band",
        "Concert Band",
        "Instruments",
        "Musician",
        "Orchestra",
        "Rhythm Section",
        "Soloist",
    }
)
"""Listed under instruments, though none is an instrument to play."""
_SUNG = frozenset(
    {
        "Cantor",
        "Choir",
        "Chorus",
        "Coro",
        "Humming",
        "Joik",
        "Overtone Voice",
        "Scat",
        "Vocalese",
        "Voice",
        "Yodeling",
    }
)
"""The vocals that are singing, beyond those named "Vocals". Rap, speech and
whistling are listed beside them."""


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
