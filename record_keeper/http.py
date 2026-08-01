from __future__ import annotations

import httpx2


class OwnedClient:
    """An HTTP client, and whether closing this closes it too.

    Two ways to make one, because a timeout is only ever the business of
    whoever opened the connection pool: :meth:`opened` builds a client and
    closes it, and :meth:`borrowed` takes one it will leave open and says
    nothing about how long its requests may take. There is no third way where
    a timeout is accepted and quietly dropped.

    A timeout here is httpx's per-phase one — connecting, writing, reading and
    pooling each get it in full — so a request making slow progress outlives
    it. Anything needing the whole exchange bounded must say so itself.
    """

    def __init__(self, client: httpx2.AsyncClient, *, ours: bool):
        self.client = client
        self._ours = ours

    @classmethod
    def opened(cls, *, timeout_s: float) -> OwnedClient:
        """A client of this object's own, closed when it is."""
        return cls(httpx2.AsyncClient(timeout=httpx2.Timeout(timeout_s)), ours=True)

    @classmethod
    def borrowed(cls, client: httpx2.AsyncClient) -> OwnedClient:
        """Somebody else's client, left open and left alone."""
        return cls(client, ours=False)

    @classmethod
    def own_or_borrow(
        cls, client: httpx2.AsyncClient | None, *, timeout_s: float
    ) -> OwnedClient:
        """Whichever of the two a caller's optional client calls for."""
        return (
            cls.opened(timeout_s=timeout_s) if client is None else cls.borrowed(client)
        )

    async def aclose(self) -> None:
        if self._ours:
            await self.client.aclose()
