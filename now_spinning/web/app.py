from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp

from ..config import Config
from ..control import ControlClient
from .guard import Guard, own_hosts
from .live import LiveFeed


def build_app(config: Config) -> ASGIApp:
    control = ControlClient(config.control_socket)
    feed = LiveFeed(control)

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncGenerator[None, None]:
        async with feed:
            yield

    async def live(_: Request) -> Response:
        return StreamingResponse(feed.events(), media_type="text/event-stream")

    app = Starlette(
        routes=[
            Route("/api/live", live),
        ],
        lifespan=lifespan,
    )
    # Around the whole app, because Starlette answers an error outside its own
    # middleware.
    return Guard(app, hosts=own_hosts() | {*config.web.hosts})
