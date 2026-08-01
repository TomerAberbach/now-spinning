"""An identification the collection didn't recognize, kept for a second look.

A confident fingerprint that fuzzy-matches no release is what a record bought
since startup looks like. Rather than spend another identify call once the
collection catches up, the answer is kept here and offered back when the
membership it failed against has moved on.

The hold is only ever as good as the promise behind it: a collection that says
it will fetch nothing new is not worth waiting on, so a refused request holds
nothing at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..catalog.collection import Collection
from ..identify.identification import Identification
from ..journal import records


@dataclass
class _Unmatched:
    """An identification awaiting a collection that might yet contain it."""

    ident: Identification
    # The collection generation it failed against. A later one is worth
    # re-matching against.
    generation: int


class HeldIdentification:
    """The one unrecognized identification worth re-matching, if there is one."""

    def __init__(self, collection: Collection):
        self._collection = collection
        self._held: _Unmatched | None = None

    def hold(self, ident: Identification) -> None:
        """Keep an identification, and ask for the collection's new additions."""
        if not self._collection.request_additions():
            # A promise that the generation will not move on account of this
            # call. Holding an identification for an answer that is not coming
            # would hold it forever.
            return
        journal.write(
            records.CollectionAwaitingNew(artist=ident.artist, title=ident.title)
        )
        self._held = _Unmatched(ident=ident, generation=self._collection.generation)

    def take_if_ready(self, *, playing: bool) -> Identification | None:
        """The held identification, once it is worth re-matching.

        Taking it clears the hold either way: a collection that grew has had
        its chance, and one that stopped playing has lost its claim on the
        answer.
        """
        held = self._held
        if held is None:
            return None
        if not playing:
            # Whatever was playing is over, so the identification is stale.
            self._held = None
            return None
        if self._collection.generation == held.generation:
            return None
        self._held = None
        return held.ident

    def cancel(self) -> None:
        """Drop the hold: something else settled what is playing."""
        self._held = None
