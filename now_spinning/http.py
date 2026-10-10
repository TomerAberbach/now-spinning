from __future__ import annotations

from datetime import datetime
from email.utils import parsedate_to_datetime

import httpx2

from . import __version__
from .files import utc


def open_client(
    *, timeout_s: float, transport: httpx2.AsyncBaseTransport | None = None
) -> httpx2.AsyncClient:
    """``timeout_s`` is httpx's per-phase timeout, so connecting, writing,
    reading and pooling each get it in full and a slow request outlives it.
    ``transport`` stands in for the network."""
    return httpx2.AsyncClient(
        timeout=httpx2.Timeout(timeout_s),
        headers={"User-Agent": USER_AGENT},
        transport=transport,
    )


def retry_after_s(response: httpx2.Response, now: datetime) -> float | None:
    """The wait ``response``'s ``Retry-After`` asks for, in seconds or as a date
    (https://www.rfc-editor.org/rfc/rfc9110#field.retry-after), or None where it
    asks for none."""
    header = response.headers.get("Retry-After", "").strip()
    try:
        seconds = float(header)
    except ValueError:
        pass
    else:
        return seconds if seconds >= 0 else None
    try:
        retry_at = parsedate_to_datetime(header)
    except (TypeError, ValueError):
        return None
    return max(0.0, (utc(retry_at) - now).total_seconds())


USER_AGENT = f"NowSpinning/{__version__} +https://github.com/TomerAberbach/now-spinning"
"""Discogs answers a generic user agent with a 403, and Nominatim requires one that
names the caller."""
