"""Webhook delivery: build the payload and POST it away from the analysis loop.

An :class:`~record_keeper.notify.sinks.EventSink` whose background task
delivers events with exponential backoff, so a flaky network or slow
webhook never stalls the audio/analysis loop. Payload shape: an ``event``
object (``type`` plus, for ``track_identified``, the track context spread
inline), the previously dispatched ``previous_event``, and ``occurred_at``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx2

from .. import journal
from ..config import OwnedClient, WebhookConfig, http_timeout
from ..journal import records
from ..models import PlaybackEvent, TrackEnded, TrackIdentified


def _event_object(event: PlaybackEvent) -> dict[str, Any]:
    body: dict[str, Any] = {"type": event.type}
    if isinstance(event, TrackIdentified):
        body |= event.now_playing
        if event.corrects:
            # This is a different track than the track_started before it, at a
            # start time in the past: a segue, or an arbitration that came back
            # late.
            body["corrects"] = True
    if isinstance(event, TrackEnded) and event.side_ended:
        body["side_ended"] = True
    return body


def _event_type(payload: dict[str, Any]) -> str:
    event: dict[str, Any] = payload.get("event") or {}
    return event.get("type", "unknown")


def build_payload(
    event: PlaybackEvent, previous: PlaybackEvent | None
) -> dict[str, Any]:
    """Assemble the JSON body for one event."""
    return {
        "event": _event_object(event),
        "previous_event": _event_object(previous) if previous is not None else None,
        "occurred_at": event.occurred_at.isoformat().replace("+00:00", "Z"),
    }


class WebhookSink:
    """Background, retrying webhook poster.

    Built only for an enabled config, which is the one guaranteed to carry a
    ``url``; a disabled webhook is absent from the dispatcher rather than
    present and silent.
    """

    def __init__(
        self, config: WebhookConfig, *, session: httpx2.AsyncClient | None = None
    ):
        self._config = config
        self._http = OwnedClient(session)
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._worker = asyncio.create_task(self._run(), name="webhook-notifier")

    async def stop(self, *, drain: bool = True, timeout: float = 5.0) -> None:
        # Give the worker a bounded grace period to flush queued payloads
        # before cancelling it. queue.join() cannot time out and would wait
        # out the full backoff, so wait on it with a deadline instead.
        if drain and self._worker is not None:
            try:
                await asyncio.wait_for(self._queue.join(), timeout)
            except TimeoutError:
                pass
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None
        await self._http.aclose()

    async def handle(
        self, event: PlaybackEvent, previous: PlaybackEvent | None
    ) -> None:
        """Queue an event for delivery, without waiting for it to go out."""
        self._queue.put_nowait(build_payload(event, previous))

    # -- worker ---------------------------------------------------------------

    async def _run(self) -> None:
        while True:
            payload = await self._queue.get()
            try:
                if not await self._deliver(payload):
                    journal.write(
                        records.WebhookDropped(
                            event=_event_type(payload),
                            attempts=self._config.max_retries,
                        )
                    )
            finally:
                self._queue.task_done()

    async def _deliver(self, payload: dict[str, Any]) -> bool:
        """POST with exponential backoff; give up after ``max_retries``."""
        url = str(self._config.url)
        delay = self._config.backoff_base_s
        for attempt in range(1, self._config.max_retries + 1):
            try:
                response = await self._http.session.post(
                    url, json=payload, timeout=http_timeout(self._config.timeout_s)
                )
                response.raise_for_status()
                journal.write(
                    records.WebhookPosted(event=_event_type(payload), attempt=attempt)
                )
                return True
            except httpx2.HTTPError:
                if attempt >= self._config.max_retries:
                    return False
                # Exponential backoff. Cancelling the worker interrupts it,
                # so a shutdown never waits out a retry schedule.
                await asyncio.sleep(delay)
                delay *= 2
        return False
