from __future__ import annotations

import httpx2

from . import __version__

# Discogs answers a generic user agent with a 403, and Nominatim requires one
# that names the caller.
USER_AGENT = f"NowSpinning/{__version__} +https://github.com/TomerAberbach/now-spinning"


class OwnedClient:
    def __init__(self, client: httpx2.AsyncClient, *, ours: bool):
        self.client = client
        self._ours = ours

    @classmethod
    def opened(cls, *, timeout_s: float) -> OwnedClient:
        """``timeout_s`` is httpx's per-phase timeout, so connecting, writing,
        reading and pooling each get it in full and a slow request outlives it."""
        return cls(
            httpx2.AsyncClient(
                timeout=httpx2.Timeout(timeout_s),
                headers={"User-Agent": USER_AGENT},
            ),
            ours=True,
        )

    @classmethod
    def borrowed(cls, client: httpx2.AsyncClient) -> OwnedClient:
        """The client is left open and its headers untouched, so its owner must
        have put :data:`USER_AGENT` on it."""
        return cls(client, ours=False)

    @classmethod
    def own_or_borrow(
        cls, client: httpx2.AsyncClient | None, *, timeout_s: float
    ) -> OwnedClient:
        return (
            cls.opened(timeout_s=timeout_s) if client is None else cls.borrowed(client)
        )

    async def aclose(self) -> None:
        if self._ours:
            await self.client.aclose()
