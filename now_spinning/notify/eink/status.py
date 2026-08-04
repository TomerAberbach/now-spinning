"""The screens with no track to show: an icon, a headline, and what last played."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from .icons import ICON_RECORD, ICON_SLEEVE, paste_icon
from .screen import LastPlayed, Status, StatusKind
from .typeset import (
    LAST_PLAYED_MAX_LINES,
    MONO,
    SERIF_DISPLAY,
    SERIF_TEXT,
    Typesetter,
)

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

# Human labels for the screens that carry no track context. Needle-down has no
# fixed one (see NEEDLE_DOWN_VERBS).
STATUS_LABELS = {
    StatusKind.UNIDENTIFIED: "Playing",
    StatusKind.END_OF_SIDE: "End of side",
}

# A record has just gone on and nothing is known about it yet; for the several
# seconds that lasts, say so with a different verb each time. The label is
# centered at a fixed size, so an over-long one would overflow (a test guards it).
NEEDLE_DOWN_VERBS = (
    "Bopping",
    "Crackling",
    "Grooving",
    "Harmonizing",
    "Rocking",
    "Spinning",
    "Syncopating",
    "Swinging",
    "Vibing",
    "Whirring",
)

_STATUS_ICON_R = 0.17  # radius of the icon on a status screen

_TAG_TEXT = "LAST"
_TAG_TRACKING = 4


def headline(kind: StatusKind, rng: random.Random) -> str:
    """The headline for a screen with no track context."""
    if kind is StatusKind.NEEDLE_DOWN:
        return f"{rng.choice(NEEDLE_DOWN_VERBS)}…"
    return STATUS_LABELS[kind]


def draw_status(
    t: Typesetter,
    image: Image,
    draw: ImageDraw,
    status: Status,
    rng: random.Random,
) -> None:
    W, H = t.width, t.height
    cx = W // 2
    r = round(H * _STATUS_ICON_R)
    label = headline(status.kind, rng)
    label_font = t.font(SERIF_DISPLAY, 0.13)
    last_font = t.font(SERIF_TEXT, 0.05)
    icon_gap = t.sp(4)
    last_gap = t.sp(3)

    tag = _tag(t, draw)
    lines = (
        last_played(
            t, draw, status.last, last_font, W - 2 * t.sp(8) - tag.width - tag.gap
        )
        if status.last is not None
        else []
    )

    # Centered as one group: hung from a fixed y, a screen with no "last
    # played" line leaves the bottom half of the panel empty.
    label_h = t.text_h(label_font)
    total = 2 * r + icon_gap + label_h
    if lines:
        total += last_gap + t.title_h(lines, last_font)
    y = max(0, (H - total) // 2)

    _draw_glyph(image, status.kind, cx, y + r, r)
    y += 2 * r + icon_gap
    draw.text(
        (cx - draw.textlength(label, font=label_font) / 2, y),
        label,
        font=label_font,
        fill=0,
    )
    if lines:
        _draw_last_played(t, draw, lines, last_font, tag, cx, y + label_h + last_gap)


class _Tag(NamedTuple):
    """The "LAST" label beside the block it marks: its font, width, and the gap
    to the text it labels."""

    font: FreeTypeFont
    width: float
    gap: int


def _tag(t: Typesetter, draw: ImageDraw) -> _Tag:
    font = t.font(MONO, 0.03)
    return _Tag(font, t.tracked_w(draw, _TAG_TEXT, font, _TAG_TRACKING), t.sp(3))


def _draw_last_played(
    t: Typesetter,
    draw: ImageDraw,
    lines: list[str],
    font: FreeTypeFont,
    tag: _Tag,
    cx: int,
    y: int,
) -> None:
    """Draw the tagged "last played" block, centered on ``cx`` and hung from ``y``."""
    line_h = t.line_height(font)
    text_w = max(draw.textlength(line, font=font) for line in lines)
    x = cx - (tag.width + tag.gap + text_w) / 2
    # The tag sits against the middle line, so it reads as labelling the
    # whole block rather than hanging off its first line.
    middle = y + (len(lines) - 1) * line_h / 2
    t.tracked(
        draw,
        (x, t.caps_beside(middle, tag.font, font)),
        _TAG_TEXT,
        tag.font,
        _TAG_TRACKING,
    )
    for i, line in enumerate(lines):
        draw.text((x + tag.width + tag.gap, y + i * line_h), line, font=font, fill=0)


def last_played(
    t: Typesetter, draw: ImageDraw, last: LastPlayed, font: FreeTypeFont, max_w: float
) -> list[str]:
    """The track a status screen looks back on, wrapped to ``max_w``."""
    lines = t.wrap(draw, last.text, font, max_w)
    if len(lines) > LAST_PLAYED_MAX_LINES:
        lines = lines[:LAST_PLAYED_MAX_LINES]
        lines[-1] = t.truncate(draw, lines[-1], font, max_w)
    return lines


def _draw_glyph(image: Image, kind: StatusKind, cx: int, cy: int, r: int) -> None:
    # Needle down is the record coming out of its sleeve; else, the bare disc.
    icon = ICON_SLEEVE if kind is StatusKind.NEEDLE_DOWN else ICON_RECORD
    paste_icon(image, icon, cx, cy, r * 2)
