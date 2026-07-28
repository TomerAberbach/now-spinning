"""Webhook delivery: build the payload and POST it off the audio thread.

An :class:`~record_keeper.notify.events.EventSink` whose background worker
delivers events with exponential backoff, so a flaky network or slow
webhook never stalls the audio/analysis loop. Payload shape: an ``event``
object (``type`` plus, for ``playing``, the track context spread inline),
the previously dispatched ``previous_event``, and ``occurred_at``.
"""

from __future__ import annotations

import queue
import threading
import time

import requests

from .. import journal
from ..config import WebhookConfig
from ..journal import records
from .events import Event


def _event_object(event: Event) -> dict:
    return {"type": event.state.value, **(event.now_playing or {})}


def _event_type(payload: dict) -> str:
    return (payload.get("event") or {}).get("type", "unknown")


def build_payload(event: Event, previous: Event | None) -> dict:
    """Assemble the JSON body for one event."""
    return {
        "event": _event_object(event),
        "previous_event": _event_object(previous) if previous is not None else None,
        "occurred_at": event.occurred_at.isoformat().replace("+00:00", "Z"),
    }


class WebhookSink:
    """Background, retrying webhook poster."""

    def __init__(
        self, config: WebhookConfig, *, session: requests.Session | None = None
    ):
        self._config = config
        self._session = session or requests.Session()
        self._queue: queue.Queue[dict] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="webhook-notifier", daemon=True
        )
        self._thread.start()

    def stop(self, *, drain: bool = True, timeout: float = 5.0) -> None:
        # Give the worker a bounded grace period to flush queued payloads, then
        # signal stop. queue.join() can't time out and would block the full
        # backoff (or forever if the worker never started), so poll instead.
        if drain and self._thread is not None and self._thread.is_alive():
            deadline = time.monotonic() + timeout
            while not self._queue.empty() and time.monotonic() < deadline:
                time.sleep(0.05)
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def handle(self, event: Event, previous: Event | None) -> None:
        """Queue an event for delivery (non-blocking)."""
        self._queue.put(build_payload(event, previous))

    # -- worker ---------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                payload = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                if not self._deliver(payload):
                    journal.write(
                        records.WebhookDropped(
                            event=_event_type(payload),
                            attempts=self._config.max_retries,
                        )
                    )
            finally:
                self._queue.task_done()

    def _deliver(self, payload: dict) -> bool:
        """POST with exponential backoff; give up after ``max_retries``.

        With no URL configured, journal the payload instead, letting a session
        run end-to-end before a webhook receiver exists.
        """
        if self._config.url is None:
            journal.write(
                records.WebhookUnconfigured(event=_event_type(payload), payload=payload)
            )
            return True
        url = str(self._config.url)
        delay = self._config.backoff_base_s
        for attempt in range(1, self._config.max_retries + 1):
            try:
                response = self._session.post(
                    url, json=payload, timeout=self._config.timeout_s
                )
                response.raise_for_status()
                journal.write(
                    records.WebhookPosted(event=_event_type(payload), attempt=attempt)
                )
                return True
            except requests.RequestException:
                if attempt >= self._config.max_retries or self._stop.is_set():
                    return False
                # Exponential backoff, interruptible by stop().
                if self._stop.wait(delay):
                    return False
                delay *= 2
        return False
