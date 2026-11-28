"""Anyone on the network may use the web app, so these checks keep out everything
else: an address outside the network, a page that rebinds its own name to this
machine, and a page of another origin that makes a change."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def own_hosts() -> frozenset[str]:
    """The names this machine is reached by on its network."""
    name = socket.gethostname().lower().removesuffix(".local")
    return frozenset({"localhost", name, f"{name}.local"})


class Guard:
    def __init__(self, app: ASGIApp, *, hosts: Iterable[str]):
        """``hosts`` are the names requests may be addressed to. An IP address
        is always one, because rebinding takes a name."""
        self._app = app
        self._hosts = frozenset(host.lower().rstrip(".") for host in hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        refusal = self._refusal(scope)
        app = self._app if refusal is None else refusal
        await app(scope, receive, send_with_headers)

    def _refusal(self, scope: Scope) -> PlainTextResponse | None:
        client = scope.get("client")
        if client is None or not _on_the_network(client[0]):
            return PlainTextResponse("Not on this network", status_code=403)
        headers = Headers(scope=scope)
        if not self._is_own(headers.getlist("host")):
            return PlainTextResponse("Unknown host", status_code=421)
        if scope["method"] not in _SAFE_METHODS and not _same_origin(headers):
            return PlainTextResponse("Cross-origin change", status_code=403)
        return None

    def _is_own(self, hosts: list[str]) -> bool:
        name = _host_name(hosts[0]) if len(hosts) == 1 else None
        return name is not None and (name in self._hosts or _is_address(name))


_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
    # Under no-referrer a browser names the origin of the app's own forms null.
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}

_SAFE_METHODS = ("GET", "HEAD")


def _on_the_network(client: str) -> bool:
    try:
        address = ipaddress.ip_address(client)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def _host_name(host: str) -> str | None:
    """The name ``host`` holds without its port, or None where it is
    malformed."""
    try:
        parts = urlsplit(f"//{host}")
        # Parsing the port is what refuses one that is no number.
        _ = parts.port
    except ValueError:
        return None
    if parts.netloc != host or "@" in host:
        return None
    return None if parts.hostname is None else parts.hostname.rstrip(".")


def _is_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def _same_origin(headers: Headers) -> bool:
    """Every browser names the origin on a change, so a request naming none is
    from no page. ``Sec-Fetch-Site`` is sent to a secure origin alone, which
    plain HTTP off the machine is not."""
    site = headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        return urlsplit(origin).netloc.lower() == headers["host"].lower()
    except ValueError:
        return False
