from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp

from ..config import Config
from ..control import ControlClient
from .answers import Unknown, refused
from .changes import change_routes
from .collection import collection_routes
from .guard import Guard, own_hosts
from .history import history_routes
from .install import Install
from .live import LiveFeed
from .pages import page_routes
from .panel import panel_routes
from .previews import Previews
from .relay import Unreachable
from .stats import stats_routes
from .suggestions import suggestion_routes


def build_app(config: Config) -> ASGIApp:
    control = ControlClient(config.control_socket)
    feed = LiveFeed(control)
    install = Install(config)

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncGenerator[None, None]:
        async with feed:
            yield

    async def live(_: Request) -> Response:
        return StreamingResponse(feed.events(), media_type="text/event-stream")

    app = Starlette(
        # Apart from the pages, whose one route takes any path.
        routes=[
            Mount(
                "/api",
                routes=[
                    Route("/live", live),
                    *panel_routes(control, Previews(config, install)),
                    *collection_routes(config, install),
                    *history_routes(install),
                    *stats_routes(config, install),
                    *suggestion_routes(config, install),
                    *change_routes(control),
                ],
            ),
            *page_routes(),
        ],
        exception_handlers={Unreachable: _unreachable, Unknown: _unknown},
        lifespan=lifespan,
    )
    # Around the whole app, because Starlette answers an error outside its own
    # middleware.
    return Guard(app, hosts=own_hosts() | {*config.web.hosts})


async def _unreachable(_: Request, error: Exception) -> Response:
    return refused(503, str(error))


async def _unknown(_: Request, error: Exception) -> Response:
    return refused(404, str(error))
