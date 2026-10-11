from __future__ import annotations

from collections import Counter
from datetime import timedelta

from .fact import MIN_COLLECTION, FactContext, FactGroup, FactShape, named


def style_isolate(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    counts = Counter(style for release in context.releases for style in release.styles)
    alone = [style for style in context.release.styles if counts[style] == 1]
    return f"The only {alone[0]} record in the collection" if alone else None


def earliest_release(context: FactContext) -> str | None:
    if len(context.releases) < MIN_COLLECTION:
        return None
    made = context.release.original_year
    dated = [
        release.original_year
        for release in context.others
        if release.original_year is not None
    ]
    # An undated release may be the older one.
    if made is None or not dated or len(dated) < len(context.others):
        return None
    margin = min(dated) - made
    if margin < _CLEAR_YEARS:
        return None
    return f"First released {margin} years before anything else in the collection"


def artist_depth(context: FactContext) -> str | None:
    artist = context.release.artist
    if not artist or context.release.credited_to_various:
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
    return f"Arrived within a week of {named(other_release)}"


_TOGETHER = timedelta(days=7)

SHAPES = (
    FactShape("style_isolate", FactGroup.COLLECTION, rarity=0.76, find=style_isolate),
    FactShape(
        "earliest_release", FactGroup.COLLECTION, rarity=0.98, find=earliest_release
    ),
    FactShape("artist_depth", FactGroup.COLLECTION, rarity=0.63, find=artist_depth),
    FactShape(
        "arrived_together", FactGroup.COLLECTION, rarity=0.86, find=arrived_together
    ),
)


_CLEAR_YEARS = 2
"""A year apart is two records from the same era."""
