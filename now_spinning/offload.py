from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Generic, TypeVar

from . import journal
from .generation import SessionGeneration
from .journal import entries

_Value = TypeVar("_Value")


@dataclass(frozen=True)
class Answered(Generic[_Value]):
    value: _Value


@dataclass(frozen=True)
class Stale: ...


@dataclass(frozen=True)
class Failed:
    error: BaseException


@dataclass(frozen=True)
class Dropped: ...


Collected = Answered[_Value] | Stale | Failed | Dropped


class Offloaded(Generic[_Value]):
    def __init__(
        self,
        task: asyncio.Task[_Value],
        *,
        label: str,
        session_generation: SessionGeneration,
    ):
        self._task = task
        self._label = label
        self._session_generation = session_generation
        self._stamped = session_generation.value

    @property
    def done(self) -> bool:
        return self._task.done()

    def take(self) -> Collected[_Value]:
        if not self._session_generation.still_current(self._stamped):
            journal.write(entries.WorkStale(work=self._label, reason="generation"))
            return Stale()
        try:
            return Answered(self._task.result())
        except asyncio.CancelledError:
            return Dropped()
        except Exception as error:
            return Failed(error)

    def cancel(self) -> None:
        if not self._task.done():
            self._task.cancel()

    async def wait(self) -> None:
        await asyncio.gather(self._task, return_exceptions=True)

    def error(self) -> BaseException | None:
        if not self._task.done() or self._task.cancelled():
            return None
        return self._task.exception()
