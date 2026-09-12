from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

from .. import journal
from ..collection.collection import Collection
from ..collection.release import TrackRef
from ..generation import SessionGeneration
from ..journal import entries
from ..offload import Answered, Failed, Offloaded
from .identify_scheduler import Identified
from .resolve import Resolver


@dataclass
class _HeldAnswer:
    answer: Identified
    collection_generation: int
    session_generation: int
    # Where the needle was for the clip, read when the answer is held: an
    # ambiguous fingerprint defers to that, not to where the playhead has
    # since got to.
    preferred_track_ref: TrackRef | None


class HeldIdentification:
    def __init__(
        self,
        collection: Collection,
        *,
        resolve: Resolver,
        session_generation: SessionGeneration,
    ):
        self._collection = collection
        self._resolve = resolve
        self._session_generation = session_generation
        self._held_answer: _HeldAnswer | None = None
        self._rematch_offloaded: Offloaded[Identified | None] | None = None

    def hold(self, answer: Identified, *, preferred_track_ref: TrackRef | None) -> None:
        """Held against the generation the collection promises to move past.

        Where the collection promises nothing, a fetch already promised for
        an earlier answer still stands, and the newer answer takes its place
        against that one. With neither, nothing is held.
        """
        collection_generation = self._collection.request_additions()
        if collection_generation is None:
            if self._held_answer is None:
                return
            collection_generation = self._held_answer.collection_generation
        best_identification = answer.identifications[0]
        journal.write(
            entries.CollectionAwaitingNew(
                artist=best_identification.artist, title=best_identification.title
            )
        )
        self._held_answer = _HeldAnswer(
            answer=answer,
            collection_generation=collection_generation,
            session_generation=self._session_generation.value,
            preferred_track_ref=preferred_track_ref,
        )

    async def poll(self) -> None:
        held_answer = self._held_answer
        if held_answer is None or self._rematch_offloaded is not None:
            return
        if not self._session_generation.still_current(held_answer.session_generation):
            self._held_answer = None
            return
        if self._collection.generation == held_answer.collection_generation:
            return
        # Kept while the second look is out: one that finds nothing waits
        # for the next move rather than costing the answer.
        held_answer.collection_generation = self._collection.generation
        self._rematch_offloaded = Offloaded(
            asyncio.create_task(self._look_again(held_answer), name="rematch-held"),
            label="held_identification",
            session_generation=self._session_generation,
        )

    async def _look_again(self, held_answer: _HeldAnswer) -> Identified | None:
        resolution = await self._resolve(
            held_answer.answer.identifications, held_answer.preferred_track_ref
        )
        if resolution is None:
            return None
        return replace(
            held_answer.answer,
            identification=resolution.identification,
            readings=resolution.readings,
        )

    def take(self) -> Identified | None:
        rematch_offloaded = self._rematch_offloaded
        if rematch_offloaded is None or not rematch_offloaded.done:
            return None
        self._rematch_offloaded = None
        match rematch_offloaded.take():
            case Answered(value=Identified() as answer):
                self._held_answer = None
                return answer
            case Answered(value=None):
                return None
            case Failed(error=error):
                journal.write(entries.WorkFailed.of(error, work="held_identification"))
                self._held_answer = None
                return None
            case _:
                self._held_answer = None
                return None

    async def wait_for_answer(self) -> None:
        rematch_offloaded = self._rematch_offloaded
        if rematch_offloaded is not None:
            await rematch_offloaded.wait()

    def cancel(self) -> None:
        self._held_answer = None
        rematch_offloaded, self._rematch_offloaded = self._rematch_offloaded, None
        if rematch_offloaded is not None:
            rematch_offloaded.cancel()

    async def aclose(self) -> None:
        rematch_offloaded = self._rematch_offloaded
        self.cancel()
        if rematch_offloaded is not None:
            await rematch_offloaded.wait()
