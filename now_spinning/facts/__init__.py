from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..history import ToldFacts
from ..playback import Fact
from . import ahead, collection, history, played, record
from .fact import FactContext, FactGroup, FactShape
from .record import PLACED_ROLES

CATALOG: tuple[FactShape, ...] = (
    *played.SHAPES,
    *ahead.SHAPES,
    *record.SHAPES,
    *collection.SHAPES,
    *history.SHAPES,
)


def rank(
    context: FactContext, *, catalog: tuple[FactShape, ...] = CATALOG
) -> list[Fact]:
    told_facts = context.history.told_facts
    rarity = {shape.id: shape.rarity for shape in catalog}
    play_began_at = context.history.current_play(
        context.release.discogs_id, context.side_started_at
    ).began_at
    facts = fired(context, catalog=catalog)
    told_at = {
        fact.shape: told_facts.shape_told(context.release.discogs_id, fact.shape)
        for fact in facts
    }
    # Told after an earlier side of the same play, a fact would be the same
    # sentence twice in one sitting.
    untold = [
        fact
        for fact in facts
        if (at := told_at[fact.shape]) is None or at < play_began_at
    ]
    return sorted(
        untold,
        key=lambda fact: _order(
            fact, told_at[fact.shape], context, told_facts, rarity[fact.shape]
        ),
    )


def fired(
    context: FactContext, *, catalog: tuple[FactShape, ...] = CATALOG
) -> list[Fact]:
    """Every fact a shape in ``catalog`` writes for ``context``, in catalog
    order."""
    return [fact for shape in catalog if (fact := shape(context)) is not None]


def _order(
    fact: Fact,
    told_at: datetime | None,
    context: FactContext,
    told_facts: ToldFacts,
    rarity: float,
) -> tuple[object, ...]:
    return (
        told_at is not None and context.now - told_at < REPEAT_AFTER,
        _group_used(fact, told_facts),
        -rarity,
        fact.shape,
    )


REPEAT_AFTER = timedelta(days=180)
"""Long enough that a record played weekly never hears the same sentence twice, short
enough that a catalog with nothing new left repeats rather than falling silent."""


def _group_used(fact: Fact, told_facts: ToldFacts) -> datetime:
    return told_facts.group_told(fact.group) or datetime.min.replace(tzinfo=UTC)


__all__ = [
    "CATALOG",
    "PLACED_ROLES",
    "FactContext",
    "Fact",
    "FactGroup",
    "FactShape",
    "fired",
    "rank",
]
