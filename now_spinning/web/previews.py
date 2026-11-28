from __future__ import annotations

import asyncio
import importlib.util
from dataclasses import dataclass

from ..collection.collection import InMemoryCollection
from ..collection.places import CachedPlaces
from ..config import Config
from ..history import build_history_reader
from ..idle_slot import IdleSlot
from ..notify import build_idle_screens
from ..notify.eink.idle import is_sparse
from ..notify.eink.panel import rotated_size
from ..notify.eink.render import FrameRenderer
from ..notify.eink.screen import IdleDrawable
from ..thread import to_thread
from .install import Install
from .origins import place_cache


@dataclass(frozen=True)
class Preview:
    png: bytes
    sparse: bool
    """Whether the rotation passes the screen over."""


class Previews:
    """The idle screens as the panel would be painted with them now."""

    def __init__(self, config: Config, install: Install):
        self._config = config
        self._install = install
        self._renderer: FrameRenderer | None = None
        # One at a time, because a trace reads journals of megabytes.
        self._drawing = asyncio.Lock()

        self._drawing_of: dict[IdleSlot, asyncio.Task[Preview | None]] = {}
        self._history_reader = build_history_reader(config.history)

    @property
    def available(self) -> bool:
        """Whether the library the panel's screens are drawn with is
        installed."""
        return importlib.util.find_spec("PIL") is not None

    async def of(self, slot: IdleSlot) -> Preview | None:
        """None where ``slot``'s screen has nothing to show. Clients that ask
        while one is drawn share it, so no more wait than there are slots."""
        drawing = self._drawing_of.get(slot)
        if drawing is None:
            drawing = asyncio.create_task(self._draw(slot), name=f"preview-{slot}")
            self._drawing_of[slot] = drawing
            drawing.add_done_callback(lambda _: self._drawing_of.pop(slot))
        # Shielded, so one client that hangs up leaves the others theirs.
        return await asyncio.shield(drawing)

    async def _draw(self, slot: IdleSlot) -> Preview | None:
        async with self._drawing:
            screen = await self._screen(slot)
            return None if screen is None else await to_thread(self._drawn, screen)

    async def _screen(self, slot: IdleSlot) -> IdleDrawable | None:
        read = await self._install.collection()
        places = await to_thread(place_cache, self._config)
        screens = build_idle_screens(
            self._config,
            InMemoryCollection(read.releases),
            CachedPlaces(places),
            self._history_reader,
        )
        try:
            return await screens.screen_of(slot)
        finally:
            await screens.aclose()

    @property
    def _size(self) -> tuple[int, int]:
        return rotated_size(*_AS_DRIVEN, self._config.eink.rotate)

    def _drawn(self, screen: IdleDrawable) -> Preview:
        if self._renderer is None:
            self._renderer = FrameRenderer(*self._size, config=self._config.eink)
        return Preview(self._renderer.frame(screen).png(), sparse=is_sparse(screen))


_AS_DRIVEN = (960, 680)
"""The 13.3" panel's, as its driver draws."""
