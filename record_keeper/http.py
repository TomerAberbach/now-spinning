from __future__ import annotations

import httpx2


class OwnedClient:
    """An HTTP client and whether this class closes it.

    A caller may pass its own client in instead, and ``aclose`` leaves that
    one open. ``timeout_s`` reaches only a client constructed here, and it is
    httpx's per-phase timeout either way — connecting, writing, reading and
    pooling each get it in full, so a request making slow progress outlives
    it. A caller that needs the whole exchange bounded must say so itself.
    """

    def __init__(self, client: httpx2.AsyncClient | None, *, timeout_s: float):
        self.client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(timeout_s))
        self._ours = client is None

    async def aclose(self) -> None:
        if self._ours:
            await self.client.aclose()
