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
import traceback
from collections.abc import Sequence
from dataclasses import dataclass

from .. import journal
from ..collection.collection import Collection, Matches
from ..collection.release import TrackRef
from ..generation import SessionGeneration
from ..identify.identification import Identification
from ..identify.scheduler import Resolution, Resolve
from ..journal import entries


@dataclass
class _Unmatched:
    """An identification awaiting a collection that might yet contain it."""

    idents: tuple[Identification, ...]
    # The collection generation it failed against. A later one is worth
    # re-matching against.
    collection_generation: int
    # Where local tracking had the needle when the identification was taken.
    # Read here rather than when the second look goes out, because an
    # ambiguous fingerprint defers to where the needle was for the clip that
    # produced it, not to where the playhead has since got to.
    prefer: TrackRef | None


@dataclass
class _Rematching:
    """A second look out on a thread, and what the session believed when it left."""

    task: asyncio.Task[Resolution[Matches] | None]
    session_generation: int


class HeldIdentification:
    """The one unrecognized identification worth re-matching, if there is one."""

    def __init__(
        self,
        collection: Collection,
        *,
        resolve: Resolve[TrackRef, Matches],
        generation: SessionGeneration,
    ):
        self._collection = collection
        self._resolve = resolve
        self._session_generation = generation
        self._held: _Unmatched | None = None
        self._looking: _Rematching | None = None

    def hold(
        self, idents: Sequence[Identification], prefer: TrackRef | None = None
    ) -> None:
        """Keep an identification, and ask for the collection's new additions."""
        collection_generation = self._collection.request_additions()
        if collection_generation is None:
            # Nothing will come of the request. Holding an identification for
            # an answer that is not coming would hold it forever.
            return
        best = idents[0]
        journal.write(
            entries.CollectionAwaitingNew(artist=best.artist, title=best.title)
        )
        self._held = _Unmatched(
            idents=tuple(idents),
            collection_generation=collection_generation,
            prefer=prefer,
        )

    async def poll(self, *, playing: bool) -> None:
        """Look again, once the collection has moved and nothing is already out.

        Taking the hold clears it either way: a collection that grew has had
        its chance, and one that stopped playing has lost its claim on the
        answer.
        """
        held = self._held
        if held is None or self._looking is not None:
            return
        if not playing:
            # Whatever was playing is over, so the identification is stale.
            self._held = None
            return
        if self._collection.generation == held.collection_generation:
            return
        self._held = None
        task = asyncio.ensure_future(self._resolve(held.idents, held.prefer))
        task.set_name("rematch-held")
        self._looking = _Rematching(
            task=task,
            # The value, not the counter: a copy of what the session believed
            # when the second look went out.
            session_generation=self._session_generation.value,
        )

    def take(self) -> tuple[Identification, Matches] | None:
        """What the grown collection made of it, once that has come back."""
        looking = self._looking
        if looking is None or not looking.task.done():
            return None
        self._looking = None
        if not self._session_generation.still_current(looking.session_generation):
            # The needle moved while this was out: the answer is about a record
            # the session has already moved past.
            journal.write(entries.WorkStale(work="rematch", reason="generation"))
            return None
        try:
            resolution = looking.task.result()
        except asyncio.CancelledError:
            return None
        except Exception as error:
            # A failed match costs one release its name. Left to propagate it
            # would come out of the analysis loop and take the session down.
            journal.write(
                entries.WorkFailed(
                    work="rematch",
                    error=repr(error),
                    traceback="".join(traceback.format_exception(error)),
                )
            )
            return None
        if resolution is None:
            return None
        return (resolution.identification, resolution.resolved)

    async def wait_for_answer(self) -> None:
        """Wait for the second look that is out, if there is one.

        For a caller driving this by hand rather than on the loop's own
        cadence: :meth:`take` only ever reports an answer that has already
        landed, so without this there is nothing to wait on.
        """
        looking = self._looking
        if looking is not None:
            await asyncio.gather(looking.task, return_exceptions=True)

    def cancel(self) -> None:
        """Drop the hold: something else settled what is playing."""
        self._held = None
        looking, self._looking = self._looking, None
        if looking is not None and not looking.task.done():
            looking.task.cancel()

    async def aclose(self) -> None:
        """Drop what is outstanding and wait for it to actually stop."""
        looking = self._looking
        self.cancel()
        if looking is not None:
            await asyncio.gather(looking.task, return_exceptions=True)
