from __future__ import annotations

import asyncio

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..control import ControlClient, ScreenRefused
from ..idle_slot import IdleSlot
from .answers import named, refused
from .previews import Previews
from .relay import relayed


def panel_routes(control: ControlClient, previews: Previews) -> list[Route]:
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
        return Response(
            picture.png,
            media_type="image/png",
            # The page asks by when the panel was painted, so only a card's
            # progress can be out of date.
            headers={"Cache-Control": "private, max-age=60"},
        )

    async def preview(request: Request) -> Response:
        slot = named(IdleSlot, request.path_params["name"])
        if not previews.available:
            return refused(501, "previews need the eink extra")
        preview = await previews.of(slot)
        if preview is None:
            return refused(404, "that screen has nothing to show")
        return Response(
            preview.png,
            media_type="image/png",
            headers={"X-Sparse": "true" if preview.sparse else "false"},
        )

    return [
        Route("/panel/picture", picture),
        Route("/panel/previews/{name}", preview),
    ]
