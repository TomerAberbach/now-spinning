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
    prefer: TrackRef | None


class HeldIdentification:
    def __init__(
        self,
        collection: Collection,
        *,
        resolve: Resolver,
        generation: SessionGeneration,
    ):
        self._collection = collection
        self._resolve = resolve
        self._session_generation = generation
        self._held: _HeldAnswer | None = None
        self._looking: Offloaded[Identified | None] | None = None

    def hold(self, answer: Identified, *, prefer: TrackRef | None) -> None:
        collection_generation = self._collection.request_additions()
        if collection_generation is None:
            return
        best = answer.candidates[0]
        journal.write(
            entries.CollectionAwaitingNew(artist=best.artist, title=best.title)
        )
        self._held = _HeldAnswer(
            answer=answer,
            collection_generation=collection_generation,
            session_generation=self._session_generation.value,
            prefer=prefer,
        )

    async def poll(self) -> None:
        held = self._held
        if held is None or self._looking is not None:
            return
        if not self._session_generation.still_current(held.session_generation):
            self._held = None
            return
        if self._collection.generation == held.collection_generation:
            return
        self._held = None
        self._looking = Offloaded(
            asyncio.create_task(self._look_again(held), name="rematch-held"),
            work="rematch",
            generation=self._session_generation,
        )

    async def _look_again(self, held: _HeldAnswer) -> Identified | None:
        resolution = await self._resolve(held.answer.candidates, held.prefer)
        if resolution is None:
            return None
        return replace(
            held.answer,
            ident=resolution.identification,
            readings=resolution.readings,
        )

    def take(self) -> Identified | None:
        looking = self._looking
        if looking is None or not looking.done:
            return None
        self._looking = None
        match looking.collect():
            case Answered(value=Identified() as answer):
                return answer
            case Failed(error=error):
                journal.write(entries.WorkFailed.of(error, work="rematch"))
                return None
            case _:
                return None

    async def wait_for_answer(self) -> None:
        looking = self._looking
        if looking is not None:
            await looking.wait()

    def cancel(self) -> None:
        self._held = None
        looking, self._looking = self._looking, None
        if looking is not None:
            looking.cancel()

    async def aclose(self) -> None:
        looking = self._looking
        self.cancel()
        if looking is not None:
            await looking.wait()
