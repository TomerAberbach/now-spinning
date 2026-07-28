"""Liveness reporting to the service manager (systemd's sd_notify protocol).

An exit the manager can see is a failure it can restart. A process still
running but no longer analyzing anything — a wedged loop, a driver call that
never returns — is invisible: `Restart=always` never fires, and the turntable
quietly stops being watched. The analysis loop pings a deadline instead, and
the manager restarts the service when a ping doesn't arrive.

Everything here is a no-op unless the manager asked for it, so running by hand
or under a test behaves exactly as before. The protocol is a line or two on a
datagram socket, which is not worth a dependency to send.
"""

from __future__ import annotations

import os
import socket
import time

from . import journal
from .journal import records


class ServiceNotifier:
    """Sends readiness and watchdog pings, when running under a manager."""

    def __init__(self, environ: dict[str, str] | None = None):
        env = os.environ if environ is None else environ
        self._address = env.get("NOTIFY_SOCKET") or None
        # systemd publishes the watchdog deadline it will enforce. Ping at
        # half of it, as the protocol asks, so a late ping still lands.
        timeout_us = env.get("WATCHDOG_USEC")
        self._interval_s = (
            float(timeout_us) / 2_000_000.0
            if self._address and timeout_us and timeout_us.isdigit()
            else None
        )
        self._last_ping = 0.0

    @property
    def enabled(self) -> bool:
        return self._address is not None

    def ready(self) -> None:
        """Report that startup finished and the loop is about to run."""
        self._send("READY=1")

    def stopping(self) -> None:
        """Report a deliberate shutdown, so the manager doesn't call it a
        watchdog timeout."""
        self._send("STOPPING=1")

    def ping(self, now: float | None = None) -> None:
        """Report the loop is still turning; sends at most once per interval."""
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
                sock.connect(address)
                sock.sendall(message.encode("utf-8"))
        except OSError as error:
            # Reporting liveness must never be the thing that ends the
            # process; a manager that stops listening just stops hearing.
            journal.write(records.ServiceNotifyFailed(error=repr(error)))
