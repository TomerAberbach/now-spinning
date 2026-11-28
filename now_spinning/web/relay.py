from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar


class Unreachable(Exception):
    """The listening process is stopped, restarting, hung, or of another
    version."""

    def __init__(self) -> None:
        super().__init__("the turntable's process did not answer")


_Reply = TypeVar("_Reply")


async def relayed(reply: Awaitable[_Reply]) -> _Reply:
    """Raises Unreachable where no reply comes."""
    try:
        async with asyncio.timeout(_REPLY_TIMEOUT_S):
            return await reply
    except (OSError, ValueError, TimeoutError) as error:
        raise Unreachable from error


_REPLY_TIMEOUT_S = 60.0
"""A screen is answered once it is painted, behind whatever the panel is
painting."""
