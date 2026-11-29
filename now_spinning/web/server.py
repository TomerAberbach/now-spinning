from __future__ import annotations

import asyncio
import socket
from typing import cast

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from .. import journal
from ..config import Config
from ..journal import entries
from .app import build_app


def serve(config: Config) -> bool:
    """Serves until a signal stops it. False where it could not start."""
    port = config.web.port
    server = _Server(
        uvicorn.Config(
            build_app(config),
            # IPv4 alone, because an address beyond the network is told apart by
            # its range, and an IPv6 host of the network has a public one.
            host="0.0.0.0",
            port=port,
            log_config=None,
            access_log=False,
            log_level="warning",
            http=_LimitedProtocol,
            ws="none",
            server_header=False,
            # Trusting no proxy keeps the client's own address to check.
            proxy_headers=False,
            limit_concurrency=_MAX_CONNECTIONS,
            # A live stream never ends on its own.
            timeout_graceful_shutdown=_GRACE_S,
            timeout_keep_alive=_KEEP_ALIVE_S,
        )
    )
    try:
        server.run()
    except SystemExit:
        # Uvicorn logs why it cannot bind, then exits.
        pass
    except KeyboardInterrupt:
        # Uvicorn stops on the signal, then raises it again.
        pass
    return server.started


class _Server(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        if self.started:
            journal.write(entries.WebListening(port=self.config.port))


class _LimitedProtocol(H11Protocol):
    """Closes a connection past a client's share, and one that asks for nothing,
    so one client cannot take every connection."""

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        # Every connection is of this protocol, though Uvicorn declares more.
        connections = cast("set[_LimitedProtocol]", self.connections)
        held = sum(one.client_host == self.client_host for one in connections)
        if held > _MAX_CONNECTIONS_PER_CLIENT:
            transport.close()
            return
        self.loop.call_later(_REQUEST_GRACE_S, self._close_unasked)

    @property
    def client_host(self) -> str | None:
        return None if self.client is None else self.client[0]

    def _close_unasked(self) -> None:
        # Uvicorn declares the cycle without the None it begins as.
        if cast("object", self.cycle) is None and not self.transport.is_closing():
            self.transport.close()


_MAX_CONNECTIONS = 64
_MAX_CONNECTIONS_PER_CLIENT = 16
_REQUEST_GRACE_S = 5.0
_GRACE_S = 2
# As long as Chrome keeps an idle connection. A new one looks the .local name up
# again, for seconds where the name has no IPv6 address.
_KEEP_ALIVE_S = 300
