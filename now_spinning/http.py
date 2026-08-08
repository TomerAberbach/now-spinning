from __future__ import annotations

import httpx2

from . import __version__

# What every request of ours says about itself. Not a setting: Discogs
# answers a generic client with a 403 and Nominatim asks for one that names
# the caller, so identifying ourselves is a condition of making the request
# at all rather than something an install chooses. One string for every
# service, because they all want the same thing and a per-service copy is a
# per-service chance to get the URL wrong.
USER_AGENT = f"NowSpinning/{__version__} +https://github.com/TomerAberbach/now-spinning"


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
        """A client of this object's own, closed when it is.

        It carries :data:`USER_AGENT`, so every service we talk to is told
        who is calling without any of them being asked to remember.
        """
        return cls(
            httpx2.AsyncClient(
                timeout=httpx2.Timeout(timeout_s),
                headers={"User-Agent": USER_AGENT},
            ),
            ours=True,
        )

    @classmethod
    def borrowed(cls, client: httpx2.AsyncClient) -> OwnedClient:
        """Somebody else's client, left open and left alone.

        Left alone includes its headers, so a borrowed client sends
        whatever its owner set. A caller sharing one across services has to
        put :data:`USER_AGENT` on it, since the services that need it will
        refuse a request without it.
        """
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
