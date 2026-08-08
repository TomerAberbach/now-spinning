"""Finding the sentence a side ending is worth.

Not a sink: what it produces is carried by the ending itself, so every sink
receives it without one sink having to make events for the others. The
reporter asks, once, on every side ending (see docs/facts.md).

The ranking is :mod:`now_spinning.facts`, which reads nothing and decides
everything. What is here is the reading around it: the shelf from the
collection, and the record that just played found in it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .. import facts, journal, thread
from ..collection.collection import Collection
from ..journal import entries
from ..playback import Fact


class FactFinder(ABC):
    """Whatever answers "what is worth saying" when a side ends."""

    @abstractmethod
    async def find(self, release_id: int | None, side: str) -> Fact | None:
        """A sentence for this side ending, or None where there is none.

        ``release_id`` is the record that just played, or None where
        nothing identified it, which is a record there is nothing to say
        about rather than a reason to say nothing about the next one.
        """
        ...


class CollectionFactFinder(FactFinder):
    """Ranks the catalog against the record on the platter and the shelf."""

    def __init__(self, collection: Collection):
        self._collection = collection

    async def find(self, release_id: int | None, side: str) -> Fact | None:
        if release_id is None:
            return None
        fact = await thread.to_thread(self._rank, release_id, side)
        if fact is None:
            journal.write(entries.NoSideFact())
            return None
        return fact

    def _rank(self, release_id: int, side: str) -> Fact | None:
        """Rank the catalog over the shelf, and write down what it chose.

        On a thread because the shelf is compared against track by track,
        and the loop is measuring audio: a side ending is the moment the
        needle is up, but a needle can go down again while this runs.
        """
        shelf = list(self._collection.releases)
        release = next((r for r in shelf if r.discogs_id == release_id), None)
        if release is None:
            return None
        ranked = facts.rank(facts.Context(release=release, side=side, shelf=shelf))
        if not ranked:
            return None
        chosen = ranked[0]
        journal.write(
            entries.SideFact(
                text=chosen.text,
                shape=chosen.shape,
                group=str(chosen.group),
                candidates=len(ranked),
            )
        )
        return Fact(text=chosen.text, shape=chosen.shape, group=str(chosen.group))
