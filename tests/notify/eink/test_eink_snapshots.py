from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import replace
from itertools import chain
from pathlib import Path

import pytest

pytest.importorskip("PIL")

from PIL.Image import Image

from now_spinning.collection.release import Release
from now_spinning.config import EinkConfig
from now_spinning.example import Example
from now_spinning.example import load as load_example
from now_spinning.example.replay import Clock, drive
from now_spinning.notify.eink.render import FrameRenderer
from now_spinning.notify.eink.screen import (
    CardScreen,
    CoverScreen,
    HeldScreen,
    IdleScreen,
    RecordLine,
    bar,
    last_played_after,
    screen_for,
)
from now_spinning.notify.sinks import EventSink
from now_spinning.playback import PlaybackEvent, TrackIdentified
from tests import goldens
from tests.paths import EXAMPLE_DIRS


@pytest.mark.parametrize("example", EXAMPLE_DIRS, ids=[e.name for e in EXAMPLE_DIRS])
async def test_transition_snapshots(example: Path) -> None:
    loaded_example = load_example(example / "data.jsonl")
    captured = await _capture(loaded_example)

    stale = goldens.compare(
        example / "eink",
        chain(_screens(captured), _cover(example / COVER_NAME, loaded_example.release)),
    )

    assert not stale, (
        f"{example.name}: goldens out of date — if intended, rerun with "
        "UPDATE_SNAPSHOTS=1:\n  " + "\n  ".join(stale)
    )


Captured = list[tuple[PlaybackEvent, PlaybackEvent | None, float]]


async def _capture(example: Example) -> Captured:
    captured: Captured = []

    class _Sink(EventSink):
        def __init__(self, clock: Clock):
            self._clock = clock

        _previous: PlaybackEvent | None = None

        async def handle(self, event: PlaybackEvent) -> None:
            captured.append((event, self._previous, self._clock.now))
            self._previous = event

    await drive(example, _Sink)
    return captured


def _screens(captured: Captured) -> Iterator[tuple[str, Image]]:
    # Seeded, because the needle-down headline is a verb picked at random.
    renderer = FrameRenderer(_W, _H, config=EinkConfig(), rng=random.Random(0))
    n = 0
    last_track_line = None
    for i, (event, previous_event, t) in enumerate(captured):
        screen = screen_for(event, last_track_line)
        last_track_line = last_played_after(event, last_track_line)
        if isinstance(screen, HeldScreen | IdleScreen):
            continue
        desc = _desc(event, previous_event)
        yield f"{n:03d}__{desc}", renderer.frame(screen).image
        n += 1

        progress = bar(screen)
        if progress is None:
            continue
        end = captured[i + 1][2] if i + 1 < len(captured) else t + _BAR_TICK_S
        shown = progress.elapsed_ms
        k = 1
        while t + k * _BAR_TICK_S < end:
            assert isinstance(screen, CardScreen)
            ticked_card_screen = replace(
                screen, progress=progress.advanced_by(k * _BAR_TICK_S * 1000)
            )
            assert ticked_card_screen.progress is not None
            if ticked_card_screen.progress.elapsed_ms <= shown:
                break
            yield (
                f"{n:03d}__{desc}{_at(ticked_card_screen.progress.elapsed_ms)}",
                renderer.frame(ticked_card_screen).image,
            )
            n += 1
            shown = ticked_card_screen.progress.elapsed_ms
            k += 1


_W, _H = 960, 680


def _cover(path: Path, release: Release) -> Iterator[tuple[str, Image]]:
    """The cover screen with the example's own record, where its front cover
    is kept beside the example."""
    if not path.exists():
        return
    renderer = FrameRenderer(_W, _H, config=EinkConfig())
    cover_screen = CoverScreen(
        path, RecordLine(artist=release.artist, title=release.title)
    )
    yield "cover", renderer.frame(cover_screen).image


COVER_NAME = "cover.jpg"


def _desc(event: PlaybackEvent, previous_event: PlaybackEvent | None) -> str:
    prev = previous_event.type if previous_event is not None else "start"
    track = (
        event.now_playing.track.position if isinstance(event, TrackIdentified) else None
    )
    name = f"{prev}__{event.type}"
    return f"{name}_{track}" if track else name


_BAR_TICK_S = 120


def _at(offset_ms: int) -> str:
    total = offset_ms // 1000
    return f"__at{total // 60:02d}m{total % 60:02d}s"
