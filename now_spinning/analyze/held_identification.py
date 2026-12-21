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
    preferred_track_ref: TrackRef | None
    """Where the needle was for the clip, read when the answer is held: an ambiguous
    fingerprint defers to that, not to where the playhead has since got to."""
    low_confidence: bool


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
        self._look_again_offloaded: Offloaded[Identified | None] | None = None

    def hold(
        self,
        answer: Identified,
        *,
        preferred_track_ref: TrackRef | None,
        low_confidence: bool,
    ) -> None:
        """Held against the generation the collection promises to move past.

        Where the collection promises nothing, the newer answer takes the place
        of one already held, against the same generation. With neither, nothing
        is held. An answer below ``min_confidence`` never takes the place of
        one above it.
        """
        held_answer = self._held_answer
        if (
            low_confidence
            and held_answer is not None
            and not held_answer.low_confidence
        ):
            return
        collection_generation = self._collection.request_additions()
        if collection_generation is None:
            if self._held_answer is None:
                return
            collection_generation = self._held_answer.collection_generation
        else:
            best_identification = answer.identifications[0]
            journal.write(
                entries.CollectionAwaitingNew(
                    artist=best_identification.artist, title=best_identification.title
                )
            )
        self._held_answer = _HeldAnswer(
            answer=answer,
            collection_generation=collection_generation,
            preferred_track_ref=preferred_track_ref,
            low_confidence=low_confidence,
        )

    async def poll(self) -> None:
        held_answer = self._held_answer
        if held_answer is None or self._look_again_offloaded is not None:
            return
        if self._collection.generation == held_answer.collection_generation:
            return
        # Kept while the second look is out: one that finds nothing waits
        # for the next move rather than costing the answer.
        held_answer.collection_generation = self._collection.generation
        self._look_again_offloaded = Offloaded(
            asyncio.create_task(self._look_again(held_answer), name="look-again-held"),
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
        look_again_offloaded = self._look_again_offloaded
        if look_again_offloaded is None or not look_again_offloaded.done:
            return None
        self._look_again_offloaded = None
        match look_again_offloaded.take():
            case Answered(value=Identified() as answer):
                self._held_answer = None
                return answer
            case Answered(value=None):
                return None
            case Failed(error=error):
                journal.write(
                    entries.OffloadFailed.of(error, task="held_identification")
                )
                self._held_answer = None
                return None
            case _:
                self._held_answer = None
                return None

    async def wait_for_answer(self) -> None:
        look_again_offloaded = self._look_again_offloaded
        if look_again_offloaded is not None:
            await look_again_offloaded.wait()

    async def aclose(self) -> None:
        look_again_offloaded = self._look_again_offloaded
        self.cancel()
        if look_again_offloaded is not None:
            await look_again_offloaded.wait()

    def cancel(self) -> None:
        self._held_answer = None
        look_again_offloaded, self._look_again_offloaded = (
            self._look_again_offloaded,
            None,
        )
        if look_again_offloaded is not None:
            look_again_offloaded.cancel()
