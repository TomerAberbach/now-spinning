"""The screens with no track to show: an icon, a headline, and tagged lines.

Up to two lines sit under the headline, each behind a short tag: what last
played, and — once a record has finished — what to play next. They share a
left edge whatever their tags measure, so the tags read as a column rather
than as two labels that happen to be near each other.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from .icons import ICON_RECORD, ICON_SLEEVE, paste_icon
from .screen import Status, StatusKind
from .typeset import MONO, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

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

# The type on a status screen, as fractions of the panel's height.
HEADLINE_SIZE = 0.13
TEXT_SIZE = 0.05  # the tagged lines
# One size down from the tagged lines: a sentence set as large as the names
# above it competes with them for the eye, and it is the aside.
FACT_SIZE = 0.042
TAG_SIZE = 0.03
TAG_TRACKING = 4
TAG_GAP_STEP = 3  # between a tag and the text it labels, on the spacing scale

# A tagged line wraps, but only so far: past this the rest is elided, so a
# long title can't crowd out the headline above it.
TAGGED_MAX_LINES = 3

LAST_TAG = "LAST"
# A suggestion, so the tag asks rather than announces: nothing says the
# record will go on next.
_NEXT_TAG = "NEXT?"


def headline(kind: StatusKind, rng: random.Random) -> str:
    """The headline for a screen with no track context."""
    match kind:
        case StatusKind.NEEDLE_DOWN:
            return f"{rng.choice(NEEDLE_DOWN_VERBS)}…"
        case StatusKind.UNIDENTIFIED:
            return "Playing"
        case StatusKind.END_OF_SIDE:
            return "End of side"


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
    label_font = t.font(SERIF_DISPLAY, HEADLINE_SIZE)
    text_font = t.font(SERIF_TEXT, TEXT_SIZE)
    # Smaller than it looks: a display serif has about 29px of empty space
    # above its caps at this size, so the white below the icon is that much
    # more than this. Set so the icon sits about as far from the headline as
    # the headline does from the lines under it, both of them being the
    # screen's own children.
    icon_gap = t.sp(2)
    text_gap = t.sp(3)
    block_gap = t.sp(2)

    room = W - 2 * t.margin
    tagged = _tagged(t, draw, status, text_font, room)
    fact_font = t.font(SERIF_TEXT, FACT_SIZE)
    fact = [] if status.fact is None else t.wrap(draw, status.fact, fact_font, room)

    # Centered as one group: hung from a fixed y, a screen with no tagged
    # line leaves the bottom half of the panel empty.
    label_h = t.text_h(label_font)
    total = 2 * r + icon_gap + label_h
    if tagged:
        total += text_gap + _group_h(t, tagged, text_font, block_gap)
    if fact:
        total += (text_gap if tagged else block_gap) + len(fact) * t.line_height(
            fact_font
        )
    y = max(0, (H - total) // 2)

    # Needle down is the record coming out of its sleeve; else, the bare disc.
    icon = ICON_SLEEVE if status.kind is StatusKind.NEEDLE_DOWN else ICON_RECORD
    paste_icon(image, icon, cx, y + r, r * 2)
    y += 2 * r + icon_gap
    draw.text(
        (cx - draw.textlength(label, font=label_font) / 2, y),
        label,
        font=label_font,
        fill=0,
    )
    y += label_h
    if tagged:
        y += text_gap
        _draw_tagged(t, draw, tagged, text_font, cx, y, block_gap)
        y += _group_h(t, tagged, text_font, block_gap)
    if fact:
        y += text_gap if tagged else block_gap
        _draw_centered(t, draw, fact, fact_font, cx, y)


def _draw_centered(
    t: Typesetter,
    draw: ImageDraw,
    lines: list[str],
    font: FreeTypeFont,
    cx: int,
    y: int,
) -> None:
    """Lines centered on ``cx``, each on its own centre.

    Centered rather than sharing a left edge, because the tagged lines above
    are a column hung off their tags and a sentence under them is not part
    of that column.
    """
    line_h = t.line_height(font)
    for n, line in enumerate(lines):
        draw.text(
            (cx - draw.textlength(line, font=font) / 2, y + n * line_h),
            line,
            font=font,
            fill=0,
        )


def _group_h(
    t: Typesetter, blocks: list[_TaggedLines], font: FreeTypeFont, gap: int
) -> int:
    """How tall the tagged blocks stand together.

    Measured the way they are drawn, a line's advance apiece and a gap
    between blocks, plus the descender the last line hangs into.
    """
    lines = sum(len(block.lines) for block in blocks)
    return lines * t.line_height(font) + gap * (len(blocks) - 1) + t.descender(font)


def _tagged(
    t: Typesetter, draw: ImageDraw, status: Status, font: FreeTypeFont, room: float
) -> list[_TaggedLines]:
    """The tagged lines this screen shows, wrapped to what is left of the
    width once the widest tag has taken its share."""
    said = [
        (LAST_TAG, status.last.text if status.last is not None else None),
        (_NEXT_TAG, status.play_next.text if status.play_next is not None else None),
    ]
    present = [(label, text) for label, text in said if text is not None]
    if not present:
        return []
    tags = [_tag(t, draw, label) for label, _ in present]
    column = max(tag.width for tag in tags)
    return [
        _TaggedLines(tag, wrapped(t, draw, text, font, room - column - tag.gap))
        for tag, (_, text) in zip(tags, present, strict=True)
    ]


class _Tag(NamedTuple):
    """The label beside the block it marks: its text, font, width, and the gap
    to the text it labels."""

    text: str
    font: FreeTypeFont
    width: float
    gap: int


class _TaggedLines(NamedTuple):
    """One tagged line, wrapped to the room its tag left it."""

    tag: _Tag
    lines: list[str]


def _tag(t: Typesetter, draw: ImageDraw, text: str) -> _Tag:
    font = t.font(MONO, TAG_SIZE)
    return _Tag(
        text, font, t.tracked_w(draw, text, font, TAG_TRACKING), t.sp(TAG_GAP_STEP)
    )


def _draw_tagged(
    t: Typesetter,
    draw: ImageDraw,
    blocks: list[_TaggedLines],
    font: FreeTypeFont,
    cx: int,
    y: int,
    gap_between: int,
) -> None:
    """Draw the tagged lines as one column, centered on ``cx``.

    Every tag is right-aligned to a shared column and every text starts at
    the same x, so two tags of different widths still read as a column. A
    gap separates one block from the next, or two records set on adjacent
    lines read as one wrapped record.
    """
    line_h = t.line_height(font)
    column = max(block.tag.width for block in blocks)
    gap = blocks[0].tag.gap
    text_w = max(
        draw.textlength(line, font=font) for block in blocks for line in block.lines
    )
    x = cx - (column + gap + text_w) / 2
    for block in blocks:
        # The tag sits against the middle line, so it reads as labelling the
        # whole block rather than hanging off its first line.
        middle = y + (len(block.lines) - 1) * line_h / 2
        t.tracked(
            draw,
            (
                x + column - block.tag.width,
                t.caps_beside(middle, block.tag.font, font),
            ),
            block.tag.text,
            block.tag.font,
            TAG_TRACKING,
        )
        for i, line in enumerate(block.lines):
            draw.text((x + column + gap, y + i * line_h), line, font=font, fill=0)
        y += len(block.lines) * line_h + gap_between


def wrapped(
    t: Typesetter, draw: ImageDraw, text: str, font: FreeTypeFont, max_w: float
) -> list[str]:
    """A tagged screen's one line of text, wrapped and elided to ``max_w``."""
    lines = t.wrap(draw, text, font, max_w)
    if len(lines) > TAGGED_MAX_LINES:
        lines = lines[:TAGGED_MAX_LINES]
        lines[-1] = t.truncate(draw, lines[-1], font, max_w)
    return lines
