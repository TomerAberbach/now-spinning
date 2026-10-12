import asyncio
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.journal.reader import of_kind
from now_spinning.service import ServiceNotifier


@pytest.fixture
def manager_socket(short_tmp_path: Path) -> Iterator[socket.socket]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(short_tmp_path / "notify"))
    sock.settimeout(0.5)
    yield sock
    sock.close()


def test_readiness_reaches_the_manager(manager_socket: socket.socket) -> None:
    notifier = notifier_for(manager_socket)

    notifier.ready()

    assert messages(manager_socket) == ["READY=1"]


async def test_a_slow_step_holds_the_start_deadline_open(
    manager_socket: socket.socket,
) -> None:
    notifier = notifier_for(manager_socket, start_extension_s=45.0)

    async with notifier.starting_slowly():
        await asyncio.sleep(0)

    assert messages(manager_socket) == ["EXTEND_TIMEOUT_USEC=45000000"]


async def test_a_step_outlasting_one_extension_asks_for_another(
    manager_socket: socket.socket,
) -> None:
    notifier = notifier_for(manager_socket, start_extension_s=0.04)

    async with notifier.starting_slowly():
        await asyncio.sleep(0.05)

    assert len(messages(manager_socket)) >= 2


async def test_nothing_extends_the_deadline_once_the_step_is_done(
    manager_socket: socket.socket,
) -> None:
    notifier = notifier_for(manager_socket, start_extension_s=0.04)

    async with notifier.starting_slowly():
        pass
    sent = len(messages(manager_socket))
    await asyncio.sleep(0.05)

    assert messages(manager_socket) == [] and sent == 1


def test_pings_are_rationed_to_a_quarter_of_the_watchdog_deadline(
    manager_socket: socket.socket,
) -> None:
    notifier = notifier_for(manager_socket, watchdog_us="60000000")

    notifier.ping(now=1000.0)
    notifier.ping(now=1010.0)
    notifier.ping(now=1016.0)

    assert messages(manager_socket) == ["WATCHDOG=1", "WATCHDOG=1"]


def test_no_watchdog_configured_sends_no_pings(manager_socket: socket.socket) -> None:
    notifier = notifier_for(manager_socket)

    notifier.ping(now=1000.0)
    notifier.ping(now=9000.0)

    assert messages(manager_socket) == []


def test_running_outside_a_service_manager_is_a_no_op() -> None:
    notifier = ServiceNotifier({})

    notifier.ready()
    notifier.ping(now=1000.0)
    notifier.stopping()


def test_a_manager_that_stopped_listening_does_not_take_the_process_down(
    short_tmp_path: Path, journal_file: Path
) -> None:
    notifier = ServiceNotifier(
        {"NOTIFY_SOCKET": str(short_tmp_path / "nobody-is-here")}
    )

    notifier.ready()

    journal.close()
    [failed] = of_kind(journal_file, "service.notify_failed")
    assert "FileNotFoundError" in failed["error"]
    assert "Traceback" in failed["traceback"]


def test_pings_are_left_to_the_process_the_deadline_names(
    manager_socket: socket.socket,
) -> None:
    notifier = ServiceNotifier(
        {
            "NOTIFY_SOCKET": manager_socket.getsockname(),
            "WATCHDOG_USEC": "60000000",
            "WATCHDOG_PID": "1",
        }
    )

    notifier.ping(now=1000.0)

    assert messages(manager_socket) == []


def test_shutdown_is_announced_once_however_often_it_is_reported(
    manager_socket: socket.socket,
) -> None:
    notifier = notifier_for(manager_socket)

    notifier.stopping()
    notifier.stopping()

    assert messages(manager_socket) == ["STOPPING=1"]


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


def messages(sock: socket.socket) -> list[str]:
    received: list[str] = []
    while True:
        try:
            received.append(sock.recv(64).decode("utf-8"))
        except TimeoutError:
            return received
