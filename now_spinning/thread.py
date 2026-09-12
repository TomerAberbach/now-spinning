"""Running blocking work without stopping the loop.

Where the work actually runs is this module's decision, not its callers'.
They import one name and offload through it; :func:`on_the_calling_thread`
is the one place that answers differently, so a replay wanting every step
reproducible to the block says so once here rather than reaching into every
module that happens to have imported the name.
"""

from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Callable, Generator
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from typing import ParamSpec, TypeVar

_P = ParamSpec("_P")
_T = TypeVar("_T")


async def to_thread(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Await ``fn(*args, **kwargs)`` on a daemon thread.

    Cancelling the await abandons the thread rather than stopping it, because
    there is no way to interrupt arbitrary blocking code. So only offload work
    whose completion is harmless once its result is discarded.
    """
    return await _run(fn, *args, **kwargs)


@contextmanager
def on_the_calling_thread() -> Generator[None]:
    """Run offloaded work inline for as long as the block lasts.

    For driving a session on a clock that only moves when it is told to. What
    a replay offloads is pure and fast — building a clip from a dummy source,
    matching one release, recording a duration — and a real thread makes the
    result depend on how quickly one happened to get scheduled, so an example
    stops reproducing to the block. Which is also why the work runs without
    even yielding: the awaits a session gets are the ones it would get anyway.

    Not for production. Everything offloaded is offloaded because it is slow
    enough to cost the loop an inter-track gap.
    """
    global _run
    previous, _run = _run, _immediately
    try:
        yield
    finally:
        _run = previous


async def _on_a_daemon_thread(
    fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs
) -> _T:
    call = functools.partial(fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, call)


async def _immediately(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    return fn(*args, **kwargs)


class _DaemonExecutor(Executor):
    """Runs each job on its own daemon thread, and never waits for one.

    A pool would bound the thread count, but nothing here submits enough work
    for that to matter. What matters is that a job never delays shutdown, and a
    daemon thread cannot.
    """

    def submit(
        self, fn: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs
    ) -> Future[_T]:
        future: Future[_T] = Future()

        def run() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(fn(*args, **kwargs))
            except BaseException as error:  # noqa: BLE001 - relayed to the future
                future.set_exception(error)

        threading.Thread(target=run, daemon=True).start()
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        """Nothing to shut down, because no threads are pooled or joined."""


_EXECUTOR = _DaemonExecutor()
_run = _on_a_daemon_thread
