"""Running blocking work without stopping the loop.

Three things in this program cannot be coroutines: PortAudio's callback is a
foreign C thread, the e-ink panel is seconds of blocking SPI, and
``discogs_client`` is synchronous. They still have to happen, so they happen
on threads — what asyncio adds is that the loop no longer waits for them.

Every such call goes through :func:`to_thread`, never ``asyncio.to_thread``,
because the executor matters. Both a ``ThreadPoolExecutor`` and asyncio's
default executor join their workers at interpreter exit, so the process
does not go down until the last job comes back — a job that hangs for
thirty seconds delays exit by thirty seconds, measured, where a daemon
thread costs a quarter of one. An appliance the service manager is trying
to restart cannot pay that, and every worker this program had before
asyncio was already ``daemon=True``.
"""

from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future
from typing import ParamSpec, TypeVar

_P = ParamSpec("_P")
_T = TypeVar("_T")


class DaemonExecutor(Executor):
    """Runs each job on its own daemon thread, and never waits for one.

    A pool would bound the thread count, but nothing here submits enough
    work for that to be the property that matters: jobs are a panel refresh, a
    collection fetch, a convolution. Outliving a shutdown is the property that
    matters, and a daemon thread cannot.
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
        """Nothing to shut down: no threads are pooled and none are joined."""


_EXECUTOR = DaemonExecutor()


async def to_thread(fn: Callable[_P, _T], *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Await ``fn(*args, **kwargs)`` on a daemon thread.

    Cancelling the await abandons the thread rather than stopping it — there
    is no way to interrupt arbitrary blocking code — so only offload work
    whose completion is harmless once nobody is listening.
    """
    call = functools.partial(fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_EXECUTOR, call)
