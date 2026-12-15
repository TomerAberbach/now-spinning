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
    """The wait ``response``'s ``Retry-After`` asks for, at most
    ``MAX_RETRY_AFTER_S``, or None where it asks for none."""
    wait_s = _asked_wait_s(response.headers.get("Retry-After", "").strip(), now)
    return None if wait_s is None else min(wait_s, MAX_RETRY_AFTER_S)


def _asked_wait_s(header: str, now: datetime) -> float | None:
    """``header`` read as seconds or as a date
    (https://www.rfc-editor.org/rfc/rfc9110#field.retry-after)."""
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


def transient(status_code: int) -> bool:
    """Whether the same request may succeed later: a server error, a timeout or a
    rate limit. Any other 4xx refuses the request itself."""
    return status_code >= 500 or status_code == 408 or rate_limited(status_code)


def rate_limited(status_code: int) -> bool:
    return status_code == 429


MAX_RETRY_AFTER_S = 24 * 3600.0
"""A day, the longest a daily quota keeps a service refusing."""


USER_AGENT = (
    f"NowSpinning/{__version__} ( https://github.com/TomerAberbach/now-spinning )"
)
"""In the form MusicBrainz asks for, which throttles an agent it cannot contact
(https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting). Discogs answers a generic
user agent with a 403, and Nominatim requires one that names the caller."""
