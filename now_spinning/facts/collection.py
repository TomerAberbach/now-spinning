from __future__ import annotations

from collections import Counter
from datetime import timedelta

from ..collection.release import Release
from .fact import MIN_COLLECTION, FactContext, FactGroup, FactShape, possessive


def style_isolate(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    counts = Counter(style for release in context.releases for style in release.styles)
    alone = [style for style in context.release.styles if counts[style] == 1]
    return f"The only {alone[0]} record in the collection" if alone else None


def oldest(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    made = _made_in(context.release)
    if made is None:
        return None
    others = [
        year for release in context.others if (year := _made_in(release)) is not None
    ]
    if not others:
        return None
    margin = min(others) - made
    if margin < _CLEAR_YEARS:
        return None
    return f"The oldest recording in the collection, by {margin} years"


def artist_depth(context: FactContext) -> str | None:
    artist = context.release.artist
    if not artist:
        return None
    count = sum(1 for release in context.releases if release.artist == artist)
    if count < 3:
        return None
    return f"One of {count} {artist} records in the collection"


def arrived_together(context: FactContext) -> str | None:
    added = context.release.added_at
    if added is None:
        return None
    together = [
        release
        for release in context.others
        if (other := release.added_at) is not None and abs(other - added) <= _TOGETHER
    ]
    if len(together) != 1:
        return None
    other_release = together[0]
    return (
        f"Arrived within a week of {possessive(other_release.artist)} "
        f'"{other_release.title}"'
    )


_TOGETHER = timedelta(days=7)

SHAPES = (
    FactShape("style_isolate", FactGroup.COLLECTION, rarity=0.76, find=style_isolate),
    FactShape("oldest", FactGroup.COLLECTION, rarity=0.98, find=oldest),
    FactShape("artist_depth", FactGroup.COLLECTION, rarity=0.63, find=artist_depth),
    FactShape(
        "arrived_together", FactGroup.COLLECTION, rarity=0.86, find=arrived_together
    ),
)


def _made_in(release: Release) -> int | None:
    return release.original_year or release.year


_CLEAR_YEARS = 2
"""A year apart is two records from the same era."""
