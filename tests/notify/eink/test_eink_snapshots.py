"""Image snapshot tests for the e-ink renderer.

Renders every screen the panel would actually show while replaying each
``examples/*/data.jsonl`` and compares it to a committed golden PNG under
``examples/<album>/eink/``. The first run writes the goldens; a committed
golden the replay no longer renders fails the run rather than lingering.
Regenerate after an intended change with ``UPDATE_SNAPSHOTS=1 uv run pytest
tests/notify/eink/test_eink_snapshots.py``, which also prunes the goldens that
are no longer rendered.

"What the panel shows" comes from parsing each event into its screen exactly as
the sink does. A screen that holds the panel is skipped here as it is on
hardware, until something resolves the hold: a gap and a pre-identify frame
reach the panel in none of these sessions, while a side ending is drawn by the
blank behind it. Add one frame every couple of minutes of a playing track, so
the bar's advance is captured too. A small pixel tolerance absorbs sub-pixel
font rasterisation across machines while still catching layout regressions.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("PIL")

from PIL.Image import Image

from now_spinning.config import EinkConfig
from now_spinning.journal.example import Example
from now_spinning.journal.example import load as load_example
from now_spinning.notify.eink.render import Renderer
from now_spinning.notify.eink.screen import (
    Blank,
    Card,
    Held,
    Screen,
    bar,
    is_end_of_side,
    screen_for,
)
from now_spinning.notify.sinks import EventSink
from now_spinning.playback import PlaybackEnded, PlaybackEvent, TrackIdentified
from now_spinning.replay import Clock, drive
from tests import goldens
from tests.fakes import last_played_of
from tests.paths import EXAMPLES as _EXAMPLES_DIR

_W, _H = 960, 680
_BAR_TICK_S = 120  # sample a playing track's bar this often, to show it advance

EXAMPLES = sorted(p.parent for p in _EXAMPLES_DIR.glob("*/data.jsonl"))


Captured = list[tuple[PlaybackEvent, PlaybackEvent | None, float]]


async def _capture(data: Example) -> Captured:
    """Every (event, previous, wall-clock t) the pipeline dispatches."""
    captured: Captured = []

    class _Sink(EventSink):
        def __init__(self, clock: Clock):
            self._clock = clock

        _previous: PlaybackEvent | None = None

        async def handle(self, event: PlaybackEvent) -> None:
            captured.append((event, self._previous, self._clock["now"]))
            self._previous = event

    await drive(data, _Sink)
    return captured


def _desc(event: PlaybackEvent, previous: PlaybackEvent | None) -> str:
    prev = previous.type if previous is not None else "start"
    track = (
        event.now_playing.track_position if isinstance(event, TrackIdentified) else None
    )
    name = f"{prev}__{event.type}"
    return f"{name}_{track}" if track else name


def _at(offset_ms: int) -> str:
    total = offset_ms // 1000
    return f"__at{total // 60:02d}m{total % 60:02d}s"


def _screens(captured: Captured) -> Iterator[tuple[str, Image]]:
    """Yield (label, PIL image) for every screen the panel would show.

    Labels carry a running index, so lexicographic order is chronological.
    """
    # Seeded: the needle-down label is picked at random, so the goldens would
    # otherwise differ run to run.
    renderer = Renderer(_W, _H, config=EinkConfig(), rng=random.Random(0))
    n = 0
    # What a status screen names as last played: the last track named stands
    # until another is, exactly as the sink remembers it.
    context = None
    # A screen held back, and the label it would carry. A track that has not
    # identified yet is dropped where it does, so it reaches the panel in no
    # session here. A side ending is drawn by the blank behind it.
    holding: tuple[str, Screen] | None = None
    for i, (event, previous, t) in enumerate(captured):
        if isinstance(event, TrackIdentified):
            context = last_played_of(event)
        elif isinstance(event, PlaybackEnded):
            context = None
        screen = screen_for(event, context)
        if isinstance(screen, Held):
            holding = (
                None
                if screen.fallback is None
                else (_desc(event, previous), screen.fallback)
            )
            continue  # the panel keeps what it has until something resolves it
        if holding is not None:
            held_desc, held = holding
            holding = None
            if is_end_of_side(held) and isinstance(screen, Blank):
                yield f"{n:03d}__{held_desc}", renderer.frame(held).image
                n += 1
        desc = _desc(event, previous)
        yield f"{n:03d}__{desc}", renderer.frame(screen).image
        n += 1

        progress = bar(screen)
        if progress is None:
            continue
        # Advance the bar every couple of minutes until the next event (the
        # track ends / a gap starts) or the bar fills, whichever comes first.
        end = captured[i + 1][2] if i + 1 < len(captured) else t + _BAR_TICK_S
        shown = progress.elapsed_ms
        k = 1
        while t + k * _BAR_TICK_S < end:
            assert isinstance(screen, Card)
            ticked = replace(
                screen, progress=progress.advanced_by(k * _BAR_TICK_S * 1000)
            )
            assert ticked.progress is not None
            if ticked.progress.elapsed_ms <= shown:
                break  # bar is full; no more movement to show
            yield (
                f"{n:03d}__{desc}{_at(ticked.progress.elapsed_ms)}",
                renderer.frame(ticked).image,
            )
            n += 1
            shown = ticked.progress.elapsed_ms
            k += 1


@pytest.mark.parametrize(
    "example", EXAMPLES or [None], ids=[e.name for e in EXAMPLES] or ["no-examples"]
)
async def test_transition_snapshots(example: Path | None) -> None:
    if example is None:
        pytest.skip("no examples recorded yet")
    captured = await _capture(load_example(example / "data.jsonl"))

    # A golden the replay no longer renders is a behavior change as much as a
    # changed pixel is: screens the panel used to show it now skips, or shows
    # under a different label.
    stale = goldens.compare(example / "eink", _screens(captured))

    assert not stale, (
        f"{example.name}: goldens out of date — if intended, rerun with "
        "UPDATE_SNAPSHOTS=1:\n  " + "\n  ".join(stale)
    )
