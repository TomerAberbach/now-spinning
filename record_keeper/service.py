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

# Pings per watchdog deadline. The protocol asks for half the deadline, which
# leaves no margin at all: the second ping falls due exactly when the manager
# gives up, so a single long step kills the service. Nothing on the loop waits
# on the network any more, but a step still writes the journal to disk and
# waits on an offloaded sample build, either of which a loaded Pi can stretch.
# A quarter buys back a whole missed step. Extra pings cost a datagram each.
_PINGS_PER_DEADLINE = 4.0


class ServiceNotifier:
    """Sends readiness and watchdog pings, when running under a manager."""

    def __init__(self, environ: dict[str, str] | None = None):
        env = os.environ if environ is None else environ
        self._address = env.get("NOTIFY_SOCKET") or None
        # systemd publishes the watchdog deadline it will enforce, and names
        # the process it belongs to when it wants only that one answering; a
        # child inheriting the environment must not ping on its parent's
        # behalf.
        watchdog_pid = env.get("WATCHDOG_PID")
        timeout_us = env.get("WATCHDOG_USEC")
        watching_us = (
            watchdog_pid is None or watchdog_pid == str(os.getpid())
        ) and self._address
        self._interval_s = (
            float(timeout_us) / _PINGS_PER_DEADLINE / 1_000_000.0
            if watching_us and timeout_us and timeout_us.isdigit()
            else None
        )
        self._last_ping = 0.0
        self._stopping = False

    @property
    def enabled(self) -> bool:
        return self._address is not None

    def ready(self) -> None:
        """Report that startup finished and the loop is about to run."""
        self._send("READY=1")

    def stopping(self) -> None:
        """Report a deliberate shutdown, so the manager doesn't call it a
        watchdog timeout.

        Announced as soon as the decision is made rather than once teardown is
        done: closing the sinks can outlast the watchdog deadline (an e-ink
        panel's shutdown flush runs for the better part of a minute), and until
        this lands a shutdown is indistinguishable from a wedged loop. Repeats
        are dropped so the announcement can be made from wherever the decision
        happens and again on the way out.
        """
        if self._stopping:
            return
        self._stopping = True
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
                # Non-blocking: this is called from the analysis loop, and a
                # manager that stopped draining its socket must cost a
                # dropped ping rather than a stalled step. A datagram either
                # fits in the buffer now or is not worth waiting for.
                sock.settimeout(0)
                sock.connect(address)
                sock.sendall(message.encode("utf-8"))
        except OSError as error:
            # Reporting liveness must never be the thing that ends the
            # process; a manager that stops listening just stops hearing.
            journal.write(records.ServiceNotifyFailed(error=repr(error)))
