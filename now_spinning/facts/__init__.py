"""What a side can end with, ranked.

One question: of everything true about this record that a listener could
not have got from the sleeve in their hand or from the twenty minutes they
just sat through, what is worth one sentence. The answer is an ordering
rather than a single sentence, so a caller can take one for a panel or
print several for a person (``scripts/facts.py``).

Nothing here reads a file, a clock or a collection. It takes the record,
the side that just ended and the shelf around it, and every shape is a pure
function of those, so a catalog can be run against a real collection
offline the way matching and recommending can.

**Three things order the facts that fired, in this order.** A shape already
said about this record is held behind everything else, because the same
sentence twice about the same record reads as a display that has run out.
Then a group is held behind the groups that have not been used lately,
which is what keeps the side just played from being talked about twice
running while the side ahead goes unmentioned. Only then does rarity
decide, because a sentence true of half the shelf reads as filler however
well it is written and one true of two records reads as a discovery.

Rotation and repetition both need to know what was already said, and
neither can work it out from the shelf: what a fact competes against is
what the last few sides were told, which is in the listening history.
An install with no history ranks on rarity alone and repeats itself, which
is the behaviour it had before any of this.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..history import Told
from ..playback import Fact
from . import ahead, archive, played, record, shelf
from .fact import Context, Group, Shape
from .record import PLACED_ROLES

# Every shape, in no significant order: the ranking is what orders them.
CATALOG: tuple[Shape, ...] = (
    *played.SHAPES,
    *ahead.SHAPES,
    *record.SHAPES,
    *shelf.SHAPES,
    *archive.SHAPES,
)


# How long a shape said about a record waits before it may be said about
# that record again. Long enough that a record played every week does not
# get the same sentence twice, short enough that a catalog which has run
# out of new things to say starts repeating rather than falling silent.
REPEAT_AFTER = timedelta(days=180)


def rank(
    context: Context,
    *,
    told: Told | None = None,
    catalog: tuple[Shape, ...] = CATALOG,
) -> list[Fact]:
    """Every fact this side ending could be given, best first.

    ``told`` is what has already been said, and "said lately" is measured
    against the context's ``now``. Only the ranking reads it, so it is
    beside the context rather than in it. An install with neither ranks on
    rarity alone and repeats itself.
    """
    said = told or Told({}, {})
    rarity = {shape.id: shape.rarity for shape in catalog}
    facts = [fact for shape in catalog if (fact := shape(context)) is not None]
    return sorted(
        facts, key=lambda fact: _order(fact, context, said, rarity[fact.shape])
    )


def _order(
    fact: Fact, context: Context, told: Told, rarity: float
) -> tuple[object, ...]:
    """Said-before last, then the least recently used group, then rarest.

    The group is ordered by when it was last used rather than by how often,
    so a group that fired twice a year ago does not stay buried under one
    that fired once last night.
    """
    return (
        _said_before(fact, context, told),
        _group_used(fact, told),
        -rarity,
        fact.shape,
    )


def _said_before(fact: Fact, context: Context, told: Told) -> bool:
    said = told.shape_told(context.release.discogs_id, fact.shape)
    if said is None or context.now is None:
        return False
    return context.now - said < REPEAT_AFTER


def _group_used(fact: Fact, told: Told) -> datetime:
    """When this fact's group was last used, or the beginning of time.

    A group never used sorts ahead of every used one, since the whole point
    is to reach for what has not been heard lately.
    """
    return told.group_told(fact.group) or datetime.min.replace(tzinfo=UTC)


__all__ = ["CATALOG", "PLACED_ROLES", "Context", "Fact", "Group", "Shape", "rank"]
