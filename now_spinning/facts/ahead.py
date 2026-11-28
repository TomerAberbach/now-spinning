from __future__ import annotations

from datetime import datetime

from ..playback import clock_text
from .fact import (
    DAYS_PER_MONTH,
    FactContext,
    FactGroup,
    FactShape,
    named,
)
from .titles import repeats_within, same, shared_with_collection


def side_gone_cold(context: FactContext) -> str | None:
    after = context.next_side
    release_plays = context.history.plays.get(context.release.discogs_id)
    if after is None or release_plays is None:
        return None
    # Read uncut, so a side already played tonight, out of order, counts as
    # come round.
    ahead = release_plays.on_side(after)
    if not ahead:
        return None
    months = (context.now - ahead[-1]).days / DAYS_PER_MONTH
    if months < _COLD_MONTHS:
        return None
    return f"Side {after} has not come round since {context.month(ahead[-1])}"


def side_imbalance(context: FactContext) -> str | None:
    in_window = _side_history(context)
    window = context.window
    if in_window is None or window is None:
        return None
    here, ahead = in_window
    if not here or not ahead or len(here) < _MIN_SIDE_PLAYBACKS:
        return None
    if len(here) < _MIN_PLAY_RATIO * len(ahead):
        return None
    return (
        f"Side {context.side} has gone on {len(here)} times to side "
        f"{context.next_side}'s {len(ahead)} since {window}"
    )


def reprise_ahead(context: FactContext) -> str | None:
    for track in context.played:
        if not repeats_within(track.title):
            continue
        for later_track in context.later:
            if same(track.title, later_track.title):
                return f'"{track.title}" comes back on side {later_track.side}'
    return None


def guest_ahead(context: FactContext) -> str | None:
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


def long_track_ahead(context: FactContext) -> str | None:
    timed = [track for track in context.release.tracks if track.duration_ms is not None]
    if not timed:
        return None
    longest_track = max(timed, key=lambda track: track.duration_ms or 0)
    duration = longest_track.duration_ms or 0
    if duration < _LONG_TRACK_MS:
        return None
    if any(
        track.duration_ms == duration and track.index != longest_track.index
        for track in timed
    ):
        return None
    if longest_track.index not in {track.index for track in context.later}:
        return None
    return (
        f"Side {longest_track.side} holds the longest track "
        f"on the album, at {clock_text(duration)}"
    )


def side_shape_ahead(context: FactContext) -> str | None:
    after = context.next_side
    if after is None:
        return None
    played = context.release.side_duration_ms(context.side)
    ahead = context.release.side_duration_ms(after)
    if played is None or ahead is None:
        return None
    difference = ahead - played
    if abs(difference) < _SIDE_DIFFERENCE_MS:
        return None
    how = "longer" if difference > 0 else "shorter"
    return (
        f"Side {after} runs {clock_text(abs(difference))} {how} "
        f"than side {context.side}"
    )


def shared_title_ahead(context: FactContext) -> str | None:
    found = shared_with_collection(context.later, context.others)
    if found is None:
        return None
    track, release = found
    return f'"{track.title}" is on side {track.side} and on {named(release)}'


SHAPES = (
    FactShape("side_gone_cold", FactGroup.AHEAD, rarity=0.9, find=side_gone_cold),
    FactShape("side_imbalance", FactGroup.AHEAD, rarity=0.85, find=side_imbalance),
    FactShape("reprise_ahead", FactGroup.AHEAD, rarity=0.94, find=reprise_ahead),
    FactShape("guest_ahead", FactGroup.AHEAD, rarity=0.98, find=guest_ahead),
    FactShape("long_track_ahead", FactGroup.AHEAD, rarity=0.91, find=long_track_ahead),
    FactShape("side_shape_ahead", FactGroup.AHEAD, rarity=0.89, find=side_shape_ahead),
    FactShape(
        "shared_title_ahead", FactGroup.AHEAD, rarity=0.93, find=shared_title_ahead
    ),
)

_COLD_MONTHS = 3


def _side_history(
    context: FactContext,
) -> tuple[tuple[datetime, ...], tuple[datetime, ...]] | None:
    release_plays = context.in_window()
    after = context.next_side
    if release_plays is None or after is None:
        return None
    return release_plays.on_side(context.side), release_plays.on_side(after)


_MIN_SIDE_PLAYBACKS = 3

_MIN_PLAY_RATIO = 2
"""Two plays against one clears the ratio and is a coin landing the same way twice, so
the favoured side needs more before the ratio means anything."""

_LONG_TRACK_MS = 6 * 60 * 1000
_SIDE_DIFFERENCE_MS = 3 * 60 * 1000
