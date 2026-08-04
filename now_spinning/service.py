"""What the service manager is told: liveness over systemd's sd_notify
protocol, and the startup checks whose answer belongs in the journal."""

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
from .journal import entries

# How long each extension buys. Long enough that a Discogs request timing out
# and being retried is still one step of a startup that is getting on with it,
# and short enough that a startup which stops getting on with it is restarted
# while someone is still standing at the turntable.
_STARTUP_EXTENSION_S = 60.0


class ServiceNotifier:
    """Sends readiness and watchdog pings when running under a manager."""

    def __init__(
        self,
        environ: dict[str, str] | None = None,
        *,
        start_extension_s: float = _STARTUP_EXTENSION_S,
    ):
        env = os.environ if environ is None else environ
        # How long each extension buys. A parameter so a caller that has to
        # outlast one need not wait out a minute to do it.
        self._start_extension_s = start_extension_s
        self._address = _notify_address(env)
        self._interval_s = _ping_interval_s(env, self._address)
        self._last_ping = 0.0
        self._stopping = False

    @property
    def enabled(self) -> bool:
        return self._address is not None

    def ready(self) -> None:
        """Report that startup finished and the program is about to start."""
        self._send("READY=1")

    @asynccontextmanager
    async def starting_slowly(self) -> AsyncGenerator[None]:
        """Hold the start deadline open for the length of one slow step.

        The manager's start timeout runs until readiness is reported, and a
        cold-cache collection fetch is a request per release, so a fixed one
        bounds how large a collection may be before the manager kills a
        service that is working. Extending it for as long as the step runs
        makes it bound how long startup may go without a sign of life instead,
        which is what it is for.

        Scoped to the step rather than to the whole of startup: everything
        else before readiness answers a hardware call or opens a file, and a
        deadline is the only thing that catches one of those wedging.
        """
        self._extend_start_timeout()
        extending = asyncio.create_task(self._extend_repeatedly(), name="start-timeout")
        try:
            yield
        finally:
            extending.cancel()
            await asyncio.gather(extending, return_exceptions=True)

    def _extend_start_timeout(self) -> None:
        self._send(f"EXTEND_TIMEOUT_USEC={int(self._start_extension_s * 1_000_000)}")

    async def _extend_repeatedly(self) -> None:
        """Ask again well inside each extension, as the pings do.

        The first extension is sent by the caller rather than here, so a step
        that never reaches an await has still reported that it started.
        """
        while True:
            await asyncio.sleep(self._start_extension_s / _PINGS_PER_DEADLINE)
            self._extend_start_timeout()

    def stopping(self) -> None:
        """Report a deliberate shutdown, so the manager doesn't call it a
        watchdog timeout.

        Announced as soon as the decision is made rather than once teardown is
        done, because teardown can outlast the watchdog deadline.
        """
        if self._stopping:
            return
        self._stopping = True
        self._send("STOPPING=1")

    def ping(self, now: float | None = None) -> None:
        """Report the program is still running, at most once per interval."""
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
        # A leading "@" means Linux's abstract socket namespace, spelled with
        # a leading NUL in the address.
        address = "\0" + self._address[1:] if self._address[0] == "@" else self._address
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                # Non-blocking, so that we drop a ping instead of stalling. A
                # datagram either fits in the buffer now or is not worth waiting
                # for.
                sock.settimeout(0)
                sock.connect(address)
                sock.sendall(message.encode("utf-8"))
        except OSError as error:
            # Reporting liveness must never end the process.
            journal.write(entries.ServiceNotifyFailed(error=repr(error)))


def _notify_address(env: Mapping[str, str]) -> str | None:
    """The socket the manager is listening on, if it requested notification."""
    return env.get("NOTIFY_SOCKET") or None


def _ping_interval_s(env: Mapping[str, str], address: str | None) -> float | None:
    """How long between pings, or ``None`` when this process has no watchdog
    to answer.

    systemd publishes the deadline it will enforce, and names the process it
    belongs to when only that process may answer. A child inheriting the
    environment must not ping on its parent's behalf.
    """
    watchdog_pid = env.get("WATCHDOG_PID")
    if address is None or watchdog_pid not in (None, str(os.getpid())):
        return None
    timeout_us = env.get("WATCHDOG_USEC")
    if not timeout_us or not timeout_us.isdigit():
        return None
    return float(timeout_us) / _PINGS_PER_DEADLINE / 1_000_000.0


# Pings per watchdog deadline. The protocol calls for half the deadline, which
# leaves no margin, because the second ping falls due exactly when the deadline
# expires. The manager then restarts the service after one long step. A quarter
# of the deadline leaves room for a whole missed step.
_PINGS_PER_DEADLINE = 4.0


def warn_if_clock_is_unset(config_path: str) -> None:
    """Warn when the wall clock predates a file that already exists.

    Every webhook contains an ``occurred_at`` read from the wall clock, and a
    Pi has no battery-backed one. Booting without a network leaves the clock at
    whatever fake-hwclock restored, so the first events of a session can be
    stamped hours or years off. The config file's own timestamp is a lower
    bound on the present that needs no hardcoded date. The service unit orders
    itself after time-sync.target, so this catches the boots where the sync
    never happened.
    """
    try:
        written_at = datetime.fromtimestamp(Path(config_path).stat().st_mtime, UTC)
    except OSError:
        return
    now = datetime.now(UTC)
    if now < written_at:
        journal.write(
            entries.ClockUnset(
                now=now.isoformat(), config_written_at=written_at.isoformat()
            )
        )
