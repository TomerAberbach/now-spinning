from __future__ import annotations

import httpx2

from . import __version__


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


USER_AGENT = f"NowSpinning/{__version__} +https://github.com/TomerAberbach/now-spinning"
"""Discogs answers a generic user agent with a 403, and Nominatim requires one that
names the caller."""
