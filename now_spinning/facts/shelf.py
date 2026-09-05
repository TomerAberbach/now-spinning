"""Facts about this record against the rest of the shelf.

A record says nothing about the records either side of it, so everything
here is knowable only to something holding the whole collection. The catch
is size: over a shelf of fifty, a superlative is a superlative about almost
nothing, and half the styles are on one record each. So the shapes that
rank the shelf need it to be a shelf first.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from ..collection.release import Release
from .fact import Context, Group, Shape, possessive

# Below this many records, "the only" and "the oldest" describe the shelf's
# size rather than the record.
_MIN_SHELF = 20

# How close two purchases have to be to have been one.
_TOGETHER = timedelta(days=7)

# What the oldest recording has to beat the runner-up by. A year apart is
# two records from the same era, and calling one of them the oldest invites
# the reply that the other is the same age.
_CLEAR_YEARS = 2


def _added(release: Release) -> datetime | None:
    if release.date_added is None:
        return None
    try:
        return datetime.fromisoformat(release.date_added)
    except ValueError:
        return None


def _made_in(release: Release) -> int | None:
    """When the record was made, rather than when this copy was pressed."""
    return release.original_year or release.year


def style_isolate(context: Context) -> str | None:
    """D1. Nothing else on the shelf is filed under this style."""
    if len(context.shelf) < _MIN_SHELF:
        return None
    counts = Counter(style for r in context.shelf for style in r.styles)
    alone = [style for style in context.release.styles if counts[style] == 1]
    return f"The only {alone[0]} record on the shelf" if alone else None


def oldest(context: Context) -> str | None:
    """D2. The oldest recording here, by a clear margin."""
    if len(context.shelf) < _MIN_SHELF:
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
    return f"The oldest recording on the shelf, by {margin} years"


def artist_depth(context: Context) -> str | None:
    """D3. How much of this act the shelf holds.

    A count rather than an ordinal: nothing makes this the fourth record by
    an artist rather than the second, so an ordinal would be reporting the
    order the collection happened to be fetched in.
    """
    artist = context.release.artist
    if not artist:
        return None
    count = sum(1 for release in context.shelf if release.artist == artist)
    if count < 3:
        return None
    return f"One of {count} {artist} records on this shelf"


def arrived_together(context: Context) -> str | None:
    """D4. One other record came home the same week as this one.

    Discogs shelf tenure predates the listening history, so this is the one
    shape here that may speak about a time before anything was watching.
    """
    added = _added(context.release)
    if added is None:
        return None
    together = [
        release
        for release in context.others
        if (other := _added(release)) is not None and abs(other - added) <= _TOGETHER
    ]
    if len(together) != 1:
        return None
    other_release = together[0]
    return (
        f"Arrived the same week as {possessive(other_release.artist)} "
        f'"{other_release.title}"'
    )


SHAPES = (
    Shape("style_isolate", Group.SHELF, rarity=0.76, find=style_isolate),
    Shape("oldest", Group.SHELF, rarity=0.98, find=oldest),
    Shape("artist_depth", Group.SHELF, rarity=0.63, find=artist_depth),
    Shape("arrived_together", Group.SHELF, rarity=0.86, find=arrived_together),
)
