"""Finding the sentence a side ending is worth.

Not a sink: what it produces is carried by the ending itself, so every sink
receives it without one sink having to make events for the others. The
reporter asks, once, on every side ending (see docs/facts.md).

The ranking is :mod:`now_spinning.facts`, which reads nothing and decides
everything. What is here is the reading around it: the shelf from the
collection, the record that just played found in it, and where the places
it names are.

Those lookups happen on the loop and the ranking happens on a thread, which
is the opposite of how it looks. The lookups are HTTP and so are already
coroutines that yield while they wait. The ranking is title comparisons
against every record on the shelf, which yields to nothing and would hold
the loop for as long as it takes. Both run at a side ending, with the
needle up.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .. import facts, history, journal, thread
from ..collection.collection import Collection
from ..collection.places import Home, Place, PlaceBook, locate
from ..collection.release import Company, Release, by_id
from ..history import History
from ..history import facts as told_facts
from ..journal import entries
from ..playback import Fact

# The roles worth an address. Every other company a release names had no
# hand in where it was made.
_PLACED_ROLES = ("Pressed By", "Recorded At")


class FactFinder(ABC):
    """Whatever answers "what is worth saying" when a side ends."""

    @abstractmethod
    async def find(
        self, release_id: int | None, side: str, at: datetime
    ) -> Fact | None:
        """A sentence for this side ending, or None where there is none.

        ``release_id`` is the record that just played, or None where
        nothing identified it, which is a record there is nothing to say
        about rather than a reason to say nothing about the next one.

        ``at`` is when the side ended, which is what "said lately" and the
        play still going are measured against. It comes off the event, so
        a replay ranks as the session did.
        """
        ...


class CollectionFactFinder(FactFinder):
    """Ranks the catalog against the record on the platter and the shelf."""

    def __init__(
        self,
        collection: Collection,
        *,
        places: PlaceBook | None = None,
        home: Home | None = None,
        history_dir: Path | None = None,
    ):
        self._collection = collection
        self._places = places
        self._home = home
        self._dir = history_dir

    async def find(
        self, release_id: int | None, side: str, at: datetime
    ) -> Fact | None:
        if release_id is None:
            journal.write(entries.NoSideFact(reason="unidentified"))
            return None
        shelf = list(self._collection.releases)
        release = by_id(shelf, release_id)
        if release is None:
            journal.write(entries.NoSideFact(reason="not_on_shelf"))
            return None
        located = await self._locate(release)
        fact = await thread.to_thread(self._rank, release, side, shelf, located, at)
        if fact is None:
            journal.write(
                entries.NoSideFact(reason="no_shape_fired", shapes=len(facts.CATALOG))
            )
        return fact

    async def _locate(self, release: Release) -> dict[int, Place]:
        """Where the places this record names are, looking up any new ones.

        Once ever per company: a company that could not be placed is
        remembered as unplaceable, so a plant with no usable address is
        asked about once rather than at the end of every side it presses.
        """
        if self._places is None or self._home is None:
            return {}
        for company in self._to_place(release):
            place = await locate(company.discogs_id, company.name)
            self._places.remember(company.discogs_id, place)
        return {
            company.discogs_id: place
            for company in self._companies(release)
            if (place := self._places.get(company.discogs_id)) is not None
        }

    def _companies(self, release: Release) -> list[Company]:
        return [c for role in _PLACED_ROLES for c in release.made_by(role)]

    def _to_place(self, release: Release) -> list[Company]:
        assert self._places is not None
        return [
            c for c in self._companies(release) if not self._places.known(c.discogs_id)
        ]

    def _rank(
        self,
        release: Release,
        side: str,
        shelf: list[Release],
        places: dict[int, Place],
        at: datetime,
    ) -> Fact | None:
        """Rank the catalog over the shelf, and write down what it chose.

        The history is read here rather than on the loop because it is a
        directory of files, and this is already the hop that keeps the
        shelf comparisons off it.
        """
        # One pass over the archive, which holds both what was played and
        # what has already been said about it.
        archive = History() if self._dir is None else history.read(self._dir)
        ranked = facts.rank(
            facts.Context(
                release=release,
                side=side,
                shelf=shelf,
                places=places,
                home=self._home,
                plays=archive.records,
                began_at=archive.began_at,
                now=at,
                # The zone the machine playing the record is set to, so a
                # shape that says "after noon" means the listener's noon.
                zone=at.astimezone().tzinfo,
            ),
            told=archive.told,
        )
        if not ranked:
            return None
        chosen = ranked[0]
        journal.write(
            entries.SideFact(
                text=chosen.text,
                shape=chosen.shape,
                group=str(chosen.group),
                passed_over=[
                    {"shape": fact.shape, "group": str(fact.group)}
                    for fact in ranked[1:]
                ],
            )
        )
        if self._dir is not None:
            told_facts.write(
                self._dir,
                release,
                text=chosen.text,
                shape=chosen.shape,
                group=str(chosen.group),
                at=at,
            )
        return Fact(text=chosen.text, shape=chosen.shape, group=str(chosen.group))
