"""Liveness reporting to the service manager."""

import asyncio
import socket
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from now_spinning.service import ServiceNotifier


@pytest.fixture
def short_tmp_path() -> Iterator[Path]:
    """A temp dir short enough for a unix socket path (~100 char limit)."""
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        yield Path(directory)


@pytest.fixture
def manager(short_tmp_path: Path) -> Iterator[socket.socket]:
    """A socket standing in for the service manager's notify socket."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(short_tmp_path / "notify"))
    sock.settimeout(0.5)
    yield sock
    sock.close()


def messages(sock: socket.socket) -> list[str]:
    received: list[str] = []
    while True:
        try:
            received.append(sock.recv(64).decode("utf-8"))
        except TimeoutError:
            return received


def notifier_for(
    sock: socket.socket,
    *,
    watchdog_us: str | None = None,
    start_extension_s: float = 60.0,
) -> ServiceNotifier:
    env = {"NOTIFY_SOCKET": str(sock.getsockname())}
    if watchdog_us is not None:
        env["WATCHDOG_USEC"] = watchdog_us
    return ServiceNotifier(env, start_extension_s=start_extension_s)


def test_readiness_reaches_the_manager(manager: socket.socket) -> None:
    notifier = notifier_for(manager)

    notifier.ready()

    assert messages(manager) == ["READY=1"]


async def test_a_slow_step_holds_the_start_deadline_open(
    manager: socket.socket,
) -> None:
    notifier = notifier_for(manager, start_extension_s=45.0)

    async with notifier.starting_slowly():
        await asyncio.sleep(0)

    assert messages(manager) == ["EXTEND_TIMEOUT_USEC=45000000"]


async def test_a_step_outlasting_one_extension_asks_for_another(
    manager: socket.socket,
) -> None:
    notifier = notifier_for(manager, start_extension_s=0.04)

    async with notifier.starting_slowly():
        await asyncio.sleep(0.05)

    assert len(messages(manager)) >= 2


async def test_nothing_extends_the_deadline_once_the_step_is_done(
    manager: socket.socket,
) -> None:
    notifier = notifier_for(manager, start_extension_s=0.04)

    async with notifier.starting_slowly():
        pass
    sent = len(messages(manager))
    await asyncio.sleep(0.05)

    assert messages(manager) == [] and sent == 1


def test_pings_are_rationed_to_a_quarter_of_the_watchdog_deadline(
    manager: socket.socket,
) -> None:
    notifier = notifier_for(manager, watchdog_us="60000000")  # 60 s deadline

    notifier.ping(now=1000.0)
    notifier.ping(now=1010.0)  # too soon
    notifier.ping(now=1016.0)

    # A quarter, not the protocol's half: at half, the second ping falls due
    # exactly at the deadline, so one stretched step is enough to be killed.
    assert messages(manager) == ["WATCHDOG=1", "WATCHDOG=1"]


def test_no_watchdog_configured_sends_no_pings(manager: socket.socket) -> None:
    notifier = notifier_for(manager)

    notifier.ping(now=1000.0)
    notifier.ping(now=9000.0)

    assert messages(manager) == []


def test_running_outside_a_service_manager_is_a_no_op() -> None:
    notifier = ServiceNotifier({})

    # Each reports to a manager that is not there, and none of them raises.
    notifier.ready()
    notifier.ping(now=1000.0)
    notifier.stopping()


def test_a_manager_that_stopped_listening_does_not_take_the_process_down(
    short_tmp_path: Path,
) -> None:
    notifier = ServiceNotifier(
        {"NOTIFY_SOCKET": str(short_tmp_path / "nobody-is-here")}
    )

    # The socket is addressed but nothing is bound to it.
    notifier.ready()


def test_pings_are_left_to_the_process_the_deadline_names(
    manager: socket.socket,
) -> None:
    notifier = ServiceNotifier(
        {
            "NOTIFY_SOCKET": manager.getsockname(),
            "WATCHDOG_USEC": "60000000",
            "WATCHDOG_PID": "1",  # not us; we only inherited the environment
        }
    )

    notifier.ping(now=1000.0)

    assert messages(manager) == []


def test_shutdown_is_announced_once_however_often_it_is_reported(
    manager: socket.socket,
) -> None:
    notifier = notifier_for(manager)

    notifier.stopping()  # from the signal handler, before teardown
    notifier.stopping()  # and again on the way out

    assert messages(manager) == ["STOPPING=1"]
