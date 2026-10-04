from __future__ import annotations

import asyncio
import os
import socket
import time
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import journal
from .clock import utc_now
from .journal import entries

_STARTUP_EXTENSION_S = 60.0
"""Long enough for a Discogs request to time out and be retried inside one extension."""


class ServiceNotifier:
    def __init__(
        self,
        environ: dict[str, str] | None = None,
        *,
        start_extension_s: float = _STARTUP_EXTENSION_S,
    ):
        env = os.environ if environ is None else environ
        self._start_extension_s = start_extension_s
        self._address = _notify_address(env)
        self._interval_s = _ping_interval_s(env, self._address)
        self._last_ping = 0.0
        self._stopping = False

    def ready(self) -> None:
        self._send("READY=1")

    @asynccontextmanager
    async def starting_slowly(self) -> AsyncGenerator[None]:
        # Sent before the task, so a step that never yields has still reported
        # that it started.
        self._extend_start_timeout()
        extension_task = asyncio.create_task(
            self._extend_repeatedly(), name="start-timeout"
        )
        try:
            yield
        finally:
            extension_task.cancel()
            await asyncio.gather(extension_task, return_exceptions=True)

    async def _extend_repeatedly(self) -> None:
        while True:
            await asyncio.sleep(self._start_extension_s / _PINGS_PER_DEADLINE)
            self._extend_start_timeout()

    def _extend_start_timeout(self) -> None:
        self._send(f"EXTEND_TIMEOUT_USEC={int(self._start_extension_s * 1_000_000)}")

    def stopping(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._send("STOPPING=1")

    def ping(self, now: float | None = None) -> None:
        if self._interval_s is None:
            return
        now = time.monotonic() if now is None else now
        if now - self._last_ping < self._interval_s:
            return
        self._last_ping = now
        self._send("WATCHDOG=1")

    def _send(self, message: str) -> None:
        if self._address is None:
            return
        # A leading "@" is Linux's abstract socket namespace, spelled with a
        # leading NUL in the address.
        address = "\0" + self._address[1:] if self._address[0] == "@" else self._address
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                # A datagram that does not fit the buffer now is dropped rather
                # than waited for.
                sock.settimeout(0)
                sock.connect(address)
                sock.sendall(message.encode("utf-8"))
        except OSError as error:
            journal.write(entries.ServiceNotifyFailed(error=repr(error)))


def _notify_address(env: Mapping[str, str]) -> str | None:
    return env.get("NOTIFY_SOCKET") or None


def _ping_interval_s(env: Mapping[str, str], address: str | None) -> float | None:
    # A child inheriting the environment must not ping for its parent.
    watchdog_pid = env.get("WATCHDOG_PID")
    if address is None or watchdog_pid not in (None, str(os.getpid())):
        return None
    timeout_us = env.get("WATCHDOG_USEC")
    if not timeout_us or not timeout_us.isdigit():
        return None
    return float(timeout_us) / _PINGS_PER_DEADLINE / 1_000_000.0


_PINGS_PER_DEADLINE = 4.0
"""The protocol suggests half the deadline, which leaves no margin: the second ping
falls due as the deadline expires, so one long step gets the service restarted. A
quarter leaves room for a whole missed step."""


def warn_if_clock_is_unset(config_path: str) -> None:
    """A Pi has no battery-backed clock, so a boot without a network runs on
    whatever fake-hwclock restored. The config file's mtime is a lower bound on
    the present that needs no hardcoded date."""
    try:
        written_at = datetime.fromtimestamp(Path(config_path).stat().st_mtime, UTC)
    except OSError:
        return
    now = utc_now()
    if now < written_at:
        journal.write(
            entries.ClockUnset(
                now=now.isoformat(), config_written_at=written_at.isoformat()
            )
        )
