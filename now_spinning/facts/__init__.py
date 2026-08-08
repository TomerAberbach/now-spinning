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

**The rarest shape that fired wins.** Two facts are separated by how few
records could have produced them, because a sentence true of half the shelf
reads as filler however well it is written, and one true of two records
reads as a discovery. What that leaves unsolved is repetition across
sessions, which needs a record of what was already shown, and rotation
across the groups, so that the side just played is talked about as often as
the side ahead. Both wait on the listening history.
"""

from __future__ import annotations

from . import ahead, archive, played, record, shelf
from .fact import Context, Fact, Group, Shape

# Every shape, in no significant order: the ranking is what orders them.
CATALOG: tuple[Shape, ...] = (
    *played.SHAPES,
    *ahead.SHAPES,
    *record.SHAPES,
    *shelf.SHAPES,
    *archive.SHAPES,
)


def rank(context: Context, *, catalog: tuple[Shape, ...] = CATALOG) -> list[Fact]:
    """Every fact this side ending could be given, rarest first."""
    rarity = {shape.id: shape.rarity for shape in catalog}
    facts = [fact for shape in catalog if (fact := shape(context)) is not None]
    return sorted(facts, key=lambda fact: (-rarity[fact.shape], fact.shape))


def best(context: Context, *, catalog: tuple[Shape, ...] = CATALOG) -> Fact | None:
    """The one fact to show, or None where this side ending has none."""
    facts = rank(context, catalog=catalog)
    return facts[0] if facts else None


__all__ = ["CATALOG", "Context", "Fact", "Group", "Shape", "best", "rank"]
