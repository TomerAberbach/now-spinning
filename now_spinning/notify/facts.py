"""Finding the sentence a side ending is worth.

Not a sink: what it produces is included in the ending itself, so every
sink receives it without one sink having to make events for the others.
The ending enricher asks, once, on every side ending (see docs/facts.md).

The ranking is :mod:`now_spinning.facts`, which reads nothing and decides
everything. What is here is the reading around it: the shelf from the
collection, the record that just played found in it, and where the places
it names are.

The geocoding happens on the loop and everything else on a thread, which
is the opposite of how it looks. The lookups are HTTP and so are already
coroutines that yield while they wait. The ranking is title comparisons
against every record on the shelf, which yields to nothing and would hold
the loop for as long as it takes, and the files around it (the places
remembered, the archive read, the choice written down) each fsync. Both
run at a side ending, with the needle up.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .. import facts, history, journal, thread
from ..collection.collection import Collection
from ..collection.geocode import Geocoder
from ..collection.places import Geography, Home, Place, PlaceBook, Unplaced
from ..collection.release import Company, Release, by_id
from ..collection.source import ContactSource
from ..history import History
from ..history import facts as told_facts
from ..journal import entries
from ..playback import Fact


class FactFinder(ABC):
    """Whatever answers "what is worth saying" when a side ends."""

    @abstractmethod
    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        """A sentence for this side ending, or None where there is none.

        ``release_id`` is the record that just played.

        ``at`` is when the side ended, which is what "said lately" and the
        play still going are measured against. It comes off the event, so
        a replay ranks as the session did.
        """
        ...


class Locator:
    """What it takes to say how far off a record was made.

    Where the turntable is, the places looked up so far, and where to look
    up the rest: a company's page for its address, and a geocoder for the
    point. One value, because none of the four is any use without the
    others, and an install that configured no location has none of it.
    """

    def __init__(
        self,
        home: Home,
        book: PlaceBook,
        *,
        contacts: ContactSource,
        geocoder: Geocoder,
    ):
        self._home = home
        self._book = book
        self._contacts = contacts
        self._geocoder = geocoder

    async def look_up(self, companies: list[Company]) -> list[tuple[int, Place | None]]:
        """Where the companies nothing has asked about are.

        Once ever per company: a company that could not be placed is
        remembered as unplaceable, so a plant with no usable address is
        asked about once rather than at the end of every side it presses.
        """
        return [
            (company.discogs_id, await self._locate(company))
            for company in companies
            if self._book.get(company.discogs_id) is Unplaced.UNASKED
        ]

    async def _locate(self, company: Company) -> Place | None:
        contact = await self._contacts.contact(company.discogs_id)
        place = None if contact is None else await self._geocoder.geocode(contact)
        if place is None:
            journal.write(entries.PlaceUnresolved(company=company.name))
        return place

    def geography(
        self, companies: list[Company], looked_up: list[tuple[int, Place | None]]
    ) -> Geography:
        """Write down what was looked up, and answer where these companies are."""
        for company_id, place in looked_up:
            self._book.remember(company_id, place)
        return Geography(
            self._book.placed(company.discogs_id for company in companies), self._home
        )


class CollectionFactFinder(FactFinder):
    """Ranks the catalog against the record on the platter and the shelf."""

    def __init__(
        self,
        collection: Collection,
        *,
        locator: Locator | None = None,
        history_dir: Path | None = None,
    ):
        self._collection = collection
        self._locator = locator
        self._dir = history_dir

    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        shelf = list(self._collection.releases)
        release = by_id(shelf, release_id)
        if release is None:
            journal.write(entries.NoSideFact(reason="not_on_shelf"))
            return None
        looked_up = (
            []
            if self._locator is None
            else await self._locator.look_up(_companies(release))
        )
        fact = await thread.to_thread(self._choose, release, side, shelf, looked_up, at)
        if fact is None:
            journal.write(
                entries.NoSideFact(reason="no_shape_fired", shapes=len(facts.CATALOG))
            )
        return fact

    def _choose(
        self,
        release: Release,
        side: str,
        shelf: list[Release],
        looked_up: list[tuple[int, Place | None]],
        at: datetime,
    ) -> Fact | None:
        """Rank the catalog over the shelf, and write down what it chose."""
        geography = (
            None
            if self._locator is None
            else self._locator.geography(_companies(release), looked_up)
        )
        archive = History() if self._dir is None else history.read(self._dir)
        ranked = facts.rank(
            facts.Context(
                release=release,
                side=side,
                shelf=shelf,
                geography=geography,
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
        self._record(release, ranked, at)
        return ranked[0]

    def _record(self, release: Release, ranked: list[Fact], at: datetime) -> None:
        """Write down the fact chosen and what it beat."""
        chosen = ranked[0]
        journal.write(
            entries.SideFact(
                text=chosen.text,
                shape=chosen.shape,
                group=chosen.group,
                passed_over=[
                    {"shape": fact.shape, "group": fact.group} for fact in ranked[1:]
                ],
            )
        )
        if self._dir is not None:
            told_facts.write(
                self._dir,
                release,
                text=chosen.text,
                shape=chosen.shape,
                group=chosen.group,
                at=at,
            )


def _companies(release: Release) -> list[Company]:
    return [c for role in facts.PLACED_ROLES for c in release.made_by(role)]
