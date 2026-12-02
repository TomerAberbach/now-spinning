from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Callable, Generator
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from typing import Any, ParamSpec, TypeVar

_P = ParamSpec("_P")
_T = TypeVar("_T")


async def to_thread(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Cancelling the await abandons the thread rather than stopping it, so
    only offload work whose completion is harmless once its result is
    discarded."""
    return await _run(fn, *args, **kwargs)


async def _on_a_daemon_thread(
    fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs
) -> _T:
    call = functools.partial(fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, call)


_run = _on_a_daemon_thread


class _DaemonExecutor(Executor):
    def __init__(self) -> None:
        self.unfinished: set[Future[Any]] = set()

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

        # Added before asyncio's own callback, so a job is discarded before the
        # loop gets its result.
        self.unfinished.add(future)
        future.add_done_callback(self.unfinished.discard)
        threading.Thread(target=run, daemon=True).start()
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        pass


_EXECUTOR = _DaemonExecutor()


def unfinished_jobs() -> frozenset[Future[Any]]:
    return frozenset(_EXECUTOR.unfinished)


@contextmanager
def on_the_calling_thread() -> Generator[None]:
    global _run
    previous, _run = _run, _immediately
    try:
        yield
    finally:
        _run = previous


async def _immediately(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    # No yield on purpose: a replay must get only the awaits a live process
    # gets anyway, or the block an answer is applied on moves.
    return fn(*args, **kwargs)
