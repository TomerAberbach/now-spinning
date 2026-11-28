from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..control import (
    ControlClient,
    QueueReply,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from ..idle_slot import IdleSlot
from ..renewal import Renewable, RenewalRefused, RenewalReply, RenewalStarted
from .answers import answered, named, refused
from .relay import relayed


class Shown(BaseModel):
    showing: str


class Queued(BaseModel):
    queued: IdleSlot
    replaced: IdleSlot | None


class Unqueued(BaseModel):
    unqueued: IdleSlot | None
    """None where nothing was queued."""


class Renewing(BaseModel):
    renewing: Renewable


def change_routes(control: ControlClient) -> list[Route]:
    showing = asyncio.Lock()

    async def show(request: Request) -> Response:
        slot = named(IdleSlot, request.path_params["name"])
        return await _shown(lambda: control.set_screen(slot))

    async def show_next(_: Request) -> Response:
        return await _shown(control.next_screen)

    async def _shown(
        change: Callable[[], Awaitable[ScreenReply]],
    ) -> Response:
        if showing.locked():
            # The panel paints one screen at a time, and one asked for waits its
            # turn in the listening process, however long the line.
            return refused(409, "another screen is being shown")
        async with showing:
            return await _relayed(change())

    async def queue(request: Request) -> Response:
        slot = named(IdleSlot, request.path_params["name"])
        return await _relayed(control.queue_screen(slot))

    async def unqueue(_: Request) -> Response:
        return await _relayed(control.unqueue_screen())

    async def renew(request: Request) -> Response:
        renewable = named(Renewable, request.path_params["name"])
        return await _relayed(control.renew(renewable))

    return [
        Route("/panel/next", show_next, methods=["POST"]),
        Route("/panel/show/{name}", show, methods=["POST"]),
        Route("/panel/queue/{name}", queue, methods=["POST"]),
        Route("/panel/unqueue", unqueue, methods=["POST"]),
        Route("/renewals/{name}", renew, methods=["POST"]),
    ]


async def _relayed(
    reply: Awaitable[ScreenReply | QueueReply | RenewalReply],
) -> Response:
    match await relayed(reply):
        case ScreenShown(screen=screen):
            return answered(Shown(showing=screen))
        case ScreenQueued(slot=slot, replaced=replaced):
            return answered(Queued(queued=slot, replaced=replaced))
        case ScreenUnqueued(slot=slot):
            return answered(Unqueued(unqueued=slot))
        case RenewalStarted(renewable=renewable):
            return answered(Renewing(renewing=renewable))
        case ScreenRefused(detail=detail) | RenewalRefused(detail=detail):
            return refused(409, detail)
