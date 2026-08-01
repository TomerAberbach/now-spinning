from __future__ import annotations

import httpx2


class OwnedClient:
    """An HTTP client and whether this class closes it.

    A caller may pass its own client in instead. ``aclose`` leaves that one
    open. That client also keeps whatever deadline it was built with, so
    ``timeout_s`` applies only to a client constructed here.
    """

    def __init__(self, client: httpx2.AsyncClient | None, *, timeout_s: float):
        self.client = client or httpx2.AsyncClient(timeout=httpx2.Timeout(timeout_s))
        self._ours = client is None

    async def aclose(self) -> None:
        if self._ours:
            await self.client.aclose()
