"""Work sent off the loop, and what it is worth when it comes back.

Two things in a session run on a task: the identify call with the fuzzy match
behind it, and the second look an unrecognized record gets once the collection
has grown. Both are started under one belief about what is playing and arrive
under whatever the session believes by then, so both stamp the session's
generation on the way out and check it on the way in.

That rule is written once here. What a failure means is not, because the two
differ: an identify call that raised is an identifier that could not be
reached, while a second look that raised costs one record its name and nothing
more. So :meth:`Offloaded.collect` answers with what happened and leaves the
caller to say what it amounts to.
"""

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
    """The work came back about the record the session is still playing."""

    value: _Value


@dataclass(frozen=True)
class Stale:
    """The needle moved while the work was out, so its answer is about a
    record the session has already moved past. Journaled where it is found."""


@dataclass(frozen=True)
class Failed:
    """The work raised. What that is worth is the caller's to say."""

    error: BaseException


@dataclass(frozen=True)
class Dropped:
    """The work was cancelled, so there is nothing to answer with."""


Collected = Answered[_Value] | Stale | Failed | Dropped


class Offloaded(Generic[_Value]):
    """One task, and what the session believed when it went out."""

    def __init__(
        self,
        task: asyncio.Task[_Value],
        *,
        work: str,
        generation: SessionGeneration,
    ):
        self._task = task
        self._work = work
        self._generation = generation
        # The value, not the counter: a copy of what the session believed
        # when the work went out.
        self._stamped = generation.value

    @property
    def done(self) -> bool:
        """Whether there is anything to collect."""
        return self._task.done()

    def collect(self) -> Collected[_Value]:
        """What the work came back with, checked against what is playing now."""
        if not self._generation.still_current(self._stamped):
            journal.write(entries.WorkStale(work=self._work, reason="generation"))
            return Stale()
        try:
            return Answered(self._task.result())
        except asyncio.CancelledError:
            return Dropped()
        except Exception as error:
            return Failed(error)

    def cancel(self) -> None:
        """Ask the work to stop, without watching it go."""
        if not self._task.done():
            self._task.cancel()

    async def wait(self) -> None:
        """Wait for the work to actually stop, whatever it stops with."""
        await asyncio.gather(self._task, return_exceptions=True)

    def error(self) -> BaseException | None:
        """What a finished task raised, if it raised anything.

        For a caller dropping work that has already come back: cancelling a
        finished task does nothing, so an error it holds would go unretrieved
        and appear only as a stray warning at collection.
        """
        if not self._task.done() or self._task.cancelled():
            return None
        return self._task.exception()
