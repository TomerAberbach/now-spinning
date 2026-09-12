"""An identification the collection didn't recognize, kept for a second look.

A confident fingerprint that fuzzy-matches no release is what a record bought
since startup looks like. Rather than spend another identify call once the
collection catches up, the answer is kept here and offered back when the
membership it failed against has moved on.

Every candidate the identifier named is kept, not the one it ranked first.
A collection that has since grown may contain the record under a candidate
ranked below it, and holding one candidate would fail the second look for the
same reason the first one failed.

The hold is only ever as good as the promise behind it: a collection that says
it will fetch nothing new is not worth waiting on, so a refused request holds
nothing at all.

Looking again is the identify task's own lookup, run a second time against a
collection that has since grown: the same call, so the two cannot drift apart
on what a fingerprint is worth. It is slow for the same reason, so it goes out
the same way — submitted, and its answer taken in a later step under the same
staleness rules. Run on the loop instead, it costs a session with a grown
collection the inter-track gap that design exists to protect.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

from .. import journal
from ..collection.collection import Collection
from ..collection.release import TrackRef
from ..generation import SessionGeneration
from ..journal import entries
from ..offload import Answered, Failed, Offloaded
from .scheduler import IdentifyAnswer, Resolve


@dataclass
class _Unmatched:
    """An identification awaiting a collection that might yet contain it."""

    # The whole answer rather than its candidates: the second look is judged
    # and anchored like the first, and the moment the clip was taken is on
    # the answer.
    answer: IdentifyAnswer
    # The collection generation it failed against. A later one is worth
    # re-matching against.
    collection_generation: int
    # The session's conclusion about what is playing when it was taken. A
    # move means the record it was about is over, or something else named it.
    session_generation: int
    # Where local tracking had the needle when the identification was taken.
    # Read here rather than when the second look goes out, because an
    # ambiguous fingerprint defers to where the needle was for the clip that
    # produced it, not to where the playhead has since got to.
    prefer: TrackRef | None


class HeldIdentification:
    """The one unrecognized identification worth re-matching, if there is one."""

    def __init__(
        self,
        collection: Collection,
        *,
        resolve: Resolve,
        generation: SessionGeneration,
    ):
        self._collection = collection
        self._resolve = resolve
        self._session_generation = generation
        self._held: _Unmatched | None = None
        self._looking: Offloaded[IdentifyAnswer | None] | None = None

    def hold(self, answer: IdentifyAnswer, prefer: TrackRef | None = None) -> None:
        """Keep an identification, and ask for the collection's new additions."""
        collection_generation = self._collection.request_additions()
        if collection_generation is None:
            # Nothing will come of the request. Holding an identification for
            # an answer that is not coming would hold it forever.
            return
        best = answer.candidates[0]
        journal.write(
            entries.CollectionAwaitingNew(artist=best.artist, title=best.title)
        )
        self._held = _Unmatched(
            answer=answer,
            collection_generation=collection_generation,
            session_generation=self._session_generation.value,
            prefer=prefer,
        )

    async def poll(self) -> None:
        """Look again, once the collection has moved and nothing is already out.

        Taking the hold clears it either way: a collection that grew has had
        its chance, and a session that has concluded something else about
        what is playing has no use for the answer.
        """
        held = self._held
        if held is None or self._looking is not None:
            return
        if not self._session_generation.still_current(held.session_generation):
            self._held = None
            return
        if self._collection.generation == held.collection_generation:
            return
        self._held = None
        task = asyncio.ensure_future(self._look_again(held))
        task.set_name("rematch-held")
        self._looking = Offloaded(
            task, work="rematch", generation=self._session_generation
        )

    async def _look_again(self, held: _Unmatched) -> IdentifyAnswer | None:
        """The held answer, resolved against the collection as it now is."""
        resolution = await self._resolve(held.answer.candidates, held.prefer)
        if resolution is None:
            return None
        return replace(
            held.answer,
            ident=resolution.identification,
            resolved=resolution.resolved,
        )

    def take(self) -> IdentifyAnswer | None:
        """What the grown collection made of it, once that has come back.

        An answer like the one the identifier gave, with what the lookup
        made of it filled in, so it is weighed and anchored the same way.
        """
        looking = self._looking
        if looking is None or not looking.done:
            return None
        self._looking = None
        match looking.collect():
            case Answered(value=IdentifyAnswer() as answer):
                return answer
            case Failed(error=error):
                # A failed match costs one release its name. Left to propagate
                # it would come out of the analysis loop and take the session
                # down.
                journal.write(entries.WorkFailed.of(error, work="rematch"))
                return None
            case _:
                return None

    async def wait_for_answer(self) -> None:
        """Wait for the second look that is out, if there is one.

        For a caller driving this by hand rather than on the loop's own
        cadence: :meth:`take` only ever reports an answer that has already
        landed, so without this there is nothing to wait on.
        """
        looking = self._looking
        if looking is not None:
            await looking.wait()

    def cancel(self) -> None:
        """Drop the hold: something else settled what is playing."""
        self._held = None
        looking, self._looking = self._looking, None
        if looking is not None:
            looking.cancel()

    async def aclose(self) -> None:
        """Drop what is outstanding and wait for it to actually stop."""
        looking = self._looking
        self.cancel()
        if looking is not None:
            await looking.wait()
