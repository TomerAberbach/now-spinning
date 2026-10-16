from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from .icons import ICON_RECORD, ICON_SLEEVE, paste_icon
from .screen import StatusKind, StatusScreen
from .typeset import MONO, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_status(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    status_screen: StatusScreen,
    rng: random.Random,
) -> None:
    W, H = typesetter.width, typesetter.height
    cx = W // 2
    r = round(H * ICON_R)
    label = headline(status_screen.kind, rng)
    label_font = typesetter.font(SERIF_DISPLAY, HEADLINE_SIZE)
    text_font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    # The headline face has empty space above its caps, so the gap looks larger.
    icon_gap = typesetter.sp(2)
    text_gap = typesetter.sp(3)
    block_gap = typesetter.sp(2)

    room = typesetter.inner_w
    tagged_lines = _tagged(typesetter, draw, status_screen, text_font, room)
    fact_font = typesetter.font(SERIF_TEXT, FACT_SIZE)
    fact_lines = (
        []
        if status_screen.fact is None
        else typesetter.wrap(draw, status_screen.fact, fact_font, room)
    )

    label_h = typesetter.text_h(label_font)
    total = 2 * r + icon_gap + label_h
    if tagged_lines:
        total += text_gap + _group_h(typesetter, tagged_lines, text_font, block_gap)
    if fact_lines:
        total += (text_gap if tagged_lines else block_gap) + len(
            fact_lines
        ) * typesetter.line_height(fact_font)
    y = max(0, (H - total) // 2)

    icon = ICON_SLEEVE if status_screen.kind is StatusKind.NEEDLE_DOWN else ICON_RECORD
    paste_icon(image, icon, cx, y + r, r * 2)
    y += 2 * r + icon_gap
    draw.text(
        (cx - draw.textlength(label, font=label_font) / 2, y),
        label,
        font=label_font,
        fill=0,
    )
    y += label_h
    if tagged_lines:
        y += text_gap
        _draw_tagged(typesetter, draw, tagged_lines, text_font, cx, y, block_gap)
        y += _group_h(typesetter, tagged_lines, text_font, block_gap)
    if fact_lines:
        y += text_gap if tagged_lines else block_gap
        draw_centered(typesetter, draw, fact_lines, fact_font, cx, y)


ICON_R = 0.17
"""A fraction of the panel's height."""


def headline(kind: StatusKind, rng: random.Random) -> str:
    match kind:
        case StatusKind.NEEDLE_DOWN:
            return f"{rng.choice(NEEDLE_DOWN_VERBS)}…"
        case StatusKind.UNIDENTIFIED:
            return "Playing"
        case StatusKind.END_OF_SIDE:
            return "End of side"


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
"""Set centered at a fixed size, so a long verb runs off the panel."""

HEADLINE_SIZE = 0.13
TEXT_SIZE = 0.05
HEADING_SIZE = 0.075
"""An idle screen's heading."""


class _Tag(NamedTuple):
    text: str
    font: FreeTypeFont
    width: float
    gap: int


class _TaggedLines(NamedTuple):
    tag: _Tag
    lines: list[str]


def _tagged(
    typesetter: Typesetter,
    draw: ImageDraw,
    status_screen: StatusScreen,
    font: FreeTypeFont,
    room: float,
) -> list[_TaggedLines]:
    tag_texts = [
        (
            LAST_TAG,
            status_screen.last_track_line.text
            if status_screen.last_track_line is not None
            else None,
        ),
        (
            NEXT_TAG,
            status_screen.suggestion_line.text
            if status_screen.suggestion_line is not None
            else None,
        ),
    ]
    present = [(label, text) for label, text in tag_texts if text is not None]
    if not present:
        return []
    tags = [_tag(typesetter, draw, label) for label, _ in present]
    column = max(tag.width for tag in tags)
    return [
        _TaggedLines(
            tag, wrapped(typesetter, draw, text, font, room - column - tag.gap)
        )
        for tag, (_, text) in zip(tags, present, strict=True)
    ]


LAST_TAG = "LAST"
NEXT_TAG = "NEXT?"
"""A question: nothing says the record will go on."""


def _tag(typesetter: Typesetter, draw: ImageDraw, text: str) -> _Tag:
    font = typesetter.font(MONO, TAG_SIZE)
    return _Tag(
        text,
        font,
        typesetter.tracked_w(draw, text, font, TAG_TRACKING),
        typesetter.sp(TAG_GAP_STEP),
    )


TAG_SIZE = 0.03
TAG_GAP_STEP = 3


def wrapped(
    typesetter: Typesetter, draw: ImageDraw, text: str, font: FreeTypeFont, max_w: float
) -> list[str]:
    lines = typesetter.wrap(draw, text, font, max_w) or [""]
    if len(lines) > TAGGED_MAX_LINES:
        lines = lines[:TAGGED_MAX_LINES]
        lines[-1] = typesetter.truncate(draw, lines[-1], font, max_w)
    return lines


TAGGED_MAX_LINES = 3
FACT_SIZE = 0.042


def _group_h(
    typesetter: Typesetter, blocks: list[_TaggedLines], font: FreeTypeFont, gap: int
) -> int:
    lines = sum(len(block.lines) for block in blocks)
    return (
        lines * typesetter.line_height(font)
        + gap * (len(blocks) - 1)
        + typesetter.descender(font)
    )


def _draw_tagged(
    typesetter: Typesetter,
    draw: ImageDraw,
    blocks: list[_TaggedLines],
    font: FreeTypeFont,
    cx: int,
    y: int,
    gap_between: int,
) -> None:
    line_h = typesetter.line_height(font)
    column = max(block.tag.width for block in blocks)
    gap = blocks[0].tag.gap
    text_w = max(
        draw.textlength(line, font=font) for block in blocks for line in block.lines
    )
    x = cx - (column + gap + text_w) / 2
    for block in blocks:
        middle = y + (len(block.lines) - 1) * line_h / 2
        typesetter.tracked(
            draw,
            (
                x + column - block.tag.width,
                typesetter.caps_beside(middle, block.tag.font, font),
            ),
            block.tag.text,
            block.tag.font,
            TAG_TRACKING,
        )
        for i, line in enumerate(block.lines):
            draw.text((x + column + gap, y + i * line_h), line, font=font, fill=0)
        y += len(block.lines) * line_h + gap_between


TAG_TRACKING = 4


def draw_headings(
    typesetter: Typesetter,
    draw: ImageDraw,
    heading: str,
    subheading: str | None,
) -> int:
    """An idle screen's heading and subheading, centered from the top.
    Answers where they end."""
    texts = [(heading, typesetter.font(SERIF_DISPLAY, HEADING_SIZE))]
    if subheading is not None:
        texts.append((subheading, typesetter.font(SERIF_TEXT, TEXT_SIZE)))
    y = typesetter.sp(4)
    for text, font in texts:
        lines = typesetter.wrap(draw, text, font, typesetter.inner_w)
        draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
        y += typesetter.block_h(lines, font) + typesetter.sp(1)
    return y


def draw_centered(
    typesetter: Typesetter,
    draw: ImageDraw,
    lines: list[str],
    font: FreeTypeFont,
    cx: int,
    y: int,
) -> None:
    line_h = typesetter.line_height(font)
    for n, line in enumerate(lines):
        draw.text(
            (cx - draw.textlength(line, font=font) / 2, y + n * line_h),
            line,
            font=font,
            fill=0,
        )
