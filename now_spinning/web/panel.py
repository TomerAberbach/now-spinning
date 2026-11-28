from __future__ import annotations

import asyncio

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..control import ControlClient, ScreenRefused
from .answers import refused
from .relay import relayed


def panel_routes(control: ControlClient) -> list[Route]:
    # One at a time, so clients cannot open many connections to the process that
    # listens.
    fetching = asyncio.Lock()

    async def picture(_: Request) -> Response:
        async with fetching:
            picture = await relayed(control.picture())
        if isinstance(picture, ScreenRefused):
            return refused(409, picture.detail)
        if picture.png is None:
            return refused(404, "the panel is yet to be painted")
        return Response(picture.png, media_type="image/png")

    return [
        Route("/api/panel/picture", picture),
    ]
