from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..history import Told
from ..playback import Fact
from . import ahead, archive, played, record, shelf
from .fact import Context, Group, Shape
from .record import PLACED_ROLES

CATALOG: tuple[Shape, ...] = (
    *played.SHAPES,
    *ahead.SHAPES,
    *record.SHAPES,
    *shelf.SHAPES,
    *archive.SHAPES,
)


# Long enough that a record played weekly never hears the same sentence
# twice, short enough that a catalog with nothing new left repeats rather
# than falling silent.
REPEAT_AFTER = timedelta(days=180)


def rank(
    context: Context,
    *,
    told: Told | None = None,
    catalog: tuple[Shape, ...] = CATALOG,
) -> list[Fact]:
    said = told or Told({}, {})
    rarity = {shape.id: shape.rarity for shape in catalog}
    facts = [fact for shape in catalog if (fact := shape(context)) is not None]
    return sorted(
        facts, key=lambda fact: _order(fact, context, said, rarity[fact.shape])
    )


def _order(
    fact: Fact, context: Context, told: Told, rarity: float
) -> tuple[object, ...]:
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
    return told.group_told(fact.group) or datetime.min.replace(tzinfo=UTC)


__all__ = ["CATALOG", "PLACED_ROLES", "Context", "Fact", "Group", "Shape", "rank"]
