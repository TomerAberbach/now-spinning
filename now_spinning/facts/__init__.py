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
    context: FactContext,
    *,
    told_facts: ToldFacts | None = None,
    catalog: tuple[FactShape, ...] = CATALOG,
) -> list[Fact]:
    told_facts = told_facts or ToldFacts({}, {})
    rarity = {shape.id: shape.rarity for shape in catalog}
    facts = [fact for shape in catalog if (fact := shape(context)) is not None]
    return sorted(
        facts, key=lambda fact: _order(fact, context, told_facts, rarity[fact.shape])
    )


def _order(
    fact: Fact, context: FactContext, told_facts: ToldFacts, rarity: float
) -> tuple[object, ...]:
    return (
        _told_before(fact, context, told_facts),
        _group_used(fact, told_facts),
        -rarity,
        fact.shape,
    )


def _told_before(fact: Fact, context: FactContext, told_facts: ToldFacts) -> bool:
    told_at = told_facts.shape_told(context.release.discogs_id, fact.shape)
    if told_at is None or context.now is None:
        return False
    return context.now - told_at < REPEAT_AFTER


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
    "rank",
]
