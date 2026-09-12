"""The type and spacing scale, and the measuring a screen composes against.

A :class:`Typesetter` lays out every screen: it owns the panel's dimensions,
loads the bundled fonts at sizes relative to the panel's height, and measures,
wraps, and fits text to a given box. Nothing here knows what a screen says,
only how big it comes out.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

_FONT_DIR = Path(__file__).parent / "fonts"
SERIF_DISPLAY = "DMSerifDisplay-Regular.ttf"  # big title
SERIF_TEXT = "InstrumentSerif-Regular.ttf"  # album, next-track title
MONO = "JetBrainsMono-Regular.ttf"  # technical labels, times
MONO_BOLD = "JetBrainsMono-Bold.ttf"  # artist

# Spacing scale. Every gap in the layout is a step on it, expressed as a
# fraction of panel height so one step is the same physical distance
# horizontally and vertically. Sizes and positions that aren't gaps are named
# by the screen that draws them instead of being snapped to the scale.
_SPACE = (0.0, 0.013, 0.026, 0.039, 0.052, 0.065, 0.078, 0.091, 0.104)

# How short balancing may leave the first line, against the longest line it
# produced. Evening out three words of similar length only picks which of two
# lopsided splits to take, and it decides that on a few percent of width; below
# this the short line has moved to the top, where it reads as an orphan rather
# than as a rag, and the greedy split is the better-looking of the two.
BALANCE_MIN_FIRST_LINE = 2 / 3


def shaping_available() -> bool:
    """Whether Raqm — HarfBuzz shaping plus FriBiDi — is loadable.

    Pillow's wheels compile Raqm in but load FriBiDi at runtime, and quietly
    fall back to an unshaped layout when it isn't found. The two disagree: the
    bundled serif faces store their kerning in ``GPOS``, which only the shaped
    layout reads, so the same string measures wider unshaped and wraps, steps
    down a size, or elides where it otherwise wouldn't. Nothing here can tell
    the two apart after the fact, so what's set is worth checking up front.
    """
    from PIL import features

    return bool(features.check("raqm"))


class Typesetter:
    """A panel to lay text out on: fonts, metrics, wrapping, and fitting."""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self._fonts: dict[tuple[str, int], FreeTypeFont] = {}

    def font(self, name: str, fraction: float) -> FreeTypeFont:
        px = max(10, round(self.height * fraction))
        cached = self._fonts.get((name, px))
        if cached is not None:
            return cached
        from PIL import ImageFont

        layout = ImageFont.Layout.RAQM
        try:
            font = ImageFont.truetype(str(_FONT_DIR / name), px, layout_engine=layout)
        except OSError:
            # Bitmap only where FreeType is missing, which the shaped
            # layout this sets type through already rules out.
            font = cast("FreeTypeFont", ImageFont.load_default(px))
        self._fonts[(name, px)] = font
        return font

    def text_h(self, font: FreeTypeFont) -> int:
        bbox = font.getbbox("AgÉ")
        return round(bbox[3] - bbox[1])

    def line_height(self, font: FreeTypeFont) -> int:
        """Leading for wrapped display-serif text.

        Under 1, because ``text_h`` measures a descender and an accent that a
        typical title line has neither of. Wrapped lines of one title must sit
        closer together than the title sits to the artist below it, or the two
        read as separate blocks instead of a heading and its subtitle.
        """
        return round(self.text_h(font) * 0.86)

    def sp(self, step: int) -> int:
        """A step on the spacing scale, in pixels."""
        return round(self.height * _SPACE[step])

    @property
    def margin(self) -> int:
        """The margin every screen keeps at the panel's sides."""
        return self.sp(8)

    def band_center(self, font: FreeTypeFont, sample: str) -> float:
        """Vertical center of a sample glyph's band, relative to the draw origin."""
        _, top, _, bottom = font.getbbox(sample)
        return (top + bottom) / 2

    def caps_beside(
        self, y: float, font: FreeTypeFont, ref_font: FreeTypeFont
    ) -> float:
        """Top-y placing an all-caps label beside mixed-case text drawn at ``y``.

        Matches the label's capital band to the text's x-height band, because
        that is where most of each one's ink sits — centering their full ink
        boxes instead leaves the label visibly misaligned. Sampling fixed glyphs
        rather than the strings themselves keeps the label from shifting between
        screens when one happens to have a descender.
        """
        return y + self.band_center(ref_font, "x") - self.band_center(font, "H")

    def descender(self, font: FreeTypeFont) -> int:
        """How far a full descender hangs below the line box.

        The leading is tighter than the font's full extent, so a descender
        falls past its notional line box by this much.
        """
        return round(font.getbbox("Hg")[3]) - self.line_height(font)

    def h_to_descender(self, lines: list[str], font: FreeTypeFont) -> int:
        """Height of wrapped lines, down to a full descender on the last.

        A fixed sample, not the last line's own ink: the space below a title is
        the same whether or not it happens to end in a descender, which hangs
        into that space. Measuring the actual string instead would drop the
        artist 20-odd pixels on "One Night" but not on "Slow Burn".
        """
        if not lines:
            return 0
        return self.line_height(font) * len(lines) + self.descender(font)

    def block_h(self, lines: list[str], font: FreeTypeFont) -> int:
        """Height of wrapped body text, from its cap line to its last descender."""
        return self.line_height(font) * (len(lines) - 1) + self.text_h(font)

    def tracked(
        self,
        draw: ImageDraw,
        xy: tuple[float, float],
        text: str,
        font: FreeTypeFont,
        spacing: float,
        fill: int = 0,
    ) -> float:
        """Draw letter-spaced text; return the x past the last glyph."""
        x, y = xy
        for ch in text:
            draw.text((x, y), ch, font=font, fill=fill)
            x += draw.textlength(ch, font=font) + spacing
        return x - spacing

    def tracked_w(
        self, draw: ImageDraw, text: str, font: FreeTypeFont, spacing: float
    ) -> float:
        return sum(draw.textlength(ch, font=font) + spacing for ch in text) - spacing

    def measure(
        self, draw: ImageDraw, text: str, font: FreeTypeFont, spacing: float
    ) -> float:
        """Rendered width, letter-spacing included. Untracked text is measured
        as a whole string so its kerning counts; tracked text glyph by glyph,
        as :meth:`tracked` draws it."""
        if not spacing:
            return draw.textlength(text, font=font)
        return self.tracked_w(draw, text, font, spacing)

    def wrap(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> list[str]:
        """Wrap to ``max_w``, with the lines evened out.

        Filling each line before starting the next packs the early lines and
        strands whatever is left on the last one — "Little Less Over" above a
        lone "You". Since the line count is already settled by then, narrowing
        the column until one more line would be needed spreads the words over
        the lines it does use, which is what CSS's ``text-wrap: balance`` does.

        Kept only while it leaves a first line worth having
        (``BALANCE_MIN_FIRST_LINE``).
        """
        return self._wrap_balanced(draw, text, font, max_w, spacing)[0]

    def _wrap_balanced(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> tuple[list[str], bool]:
        """Wrap as :meth:`wrap` does, and say whether the balance was kept."""
        greedy = self._wrap_greedy(draw, text, font, max_w, spacing)
        if len(greedy) < 2:
            return greedy, True
        # Narrowest column known to still hold them, and widest known not to.
        holds, breaks = max_w, 0.0
        while holds - breaks > 1:
            trial = (holds + breaks) / 2
            if len(self._wrap_greedy(draw, text, font, trial, spacing)) <= len(greedy):
                holds = trial
            else:
                breaks = trial
        balanced = self._wrap_greedy(draw, text, font, holds, spacing)
        widths = [self.measure(draw, line, font, spacing) for line in balanced]
        if widths[0] < max(widths) * BALANCE_MIN_FIRST_LINE:
            return greedy, False
        return balanced, True

    def _wrap_greedy(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> list[str]:
        """Break into lines, each taking as many words as it can hold.

        The gaps between words are kept as written rather than normalized, so
        a line that pads a separator wider than a single space keeps that
        padding.
        """
        words = re.split(r"(\s+)", text.strip())
        lines: list[str] = []
        current = words[0] if words else ""
        for gap, word in zip(words[1::2], words[2::2], strict=True):
            trial = f"{current}{gap}{word}"
            if not current or self.measure(draw, trial, font, spacing) <= max_w:
                current = trial
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    def truncate(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> str:
        """Always end with an ellipsis (for a line whose continuation is cut)."""
        while text and self.measure(draw, text + "…", font, spacing) > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def fit_title(
        self,
        draw: ImageDraw,
        text: str,
        name: str,
        sizes: Sequence[float],
        max_w: float,
        max_h: float,
    ) -> tuple[list[str], FreeTypeFont]:
        """Wrap the title, stepping down ``sizes`` until it fits ``(max_w, max_h)``.

        A title one step down the scale that comes out whole on a single line
        beats a wrapped one at the size above it: the step is a size the eye
        reads as deliberate, while the break is one the title didn't ask for.
        Only the one step for a title that wraps well — past that it is giving
        up more presence than an evened-out break costs. A title whose balance
        was refused has no good break to weigh against the size, so it may go
        as far down the scale as it takes to come out on one line.
        """
        for i, fraction in enumerate(sizes):
            font = self.font(name, fraction)
            lines, balanced = self._wrap_balanced(draw, text, font, max_w)
            if self.h_to_descender(lines, font) <= max_h:
                if len(lines) > 1:
                    steps = 1 if balanced else len(sizes)
                    whole = self._single_line_below(
                        draw, text, name, sizes[i + 1 : i + 1 + steps], max_w
                    )
                    if whole is not None:
                        return whole
                return lines, font
        return self._cut_title(draw, text, self.font(name, sizes[-1]), max_w, max_h)

    def _cut_title(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        max_h: float,
    ) -> tuple[list[str], FreeTypeFont]:
        """The title at ``font``, capped to the lines that fit; the last shows
        it was cut."""
        lines = self.wrap(draw, text, font, max_w)
        keep = max(1, int(max_h // self.line_height(font)))
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = self.truncate(draw, lines[-1], font, max_w)
        return lines, font

    def _single_line_below(
        self,
        draw: ImageDraw,
        text: str,
        name: str,
        sizes: Sequence[float],
        max_w: float,
    ) -> tuple[list[str], FreeTypeFont] | None:
        """The largest of ``sizes`` setting ``text`` whole on one line, if any
        does."""
        for fraction in sizes:
            font = self.font(name, fraction)
            lines = self.wrap(draw, text, font, max_w)
            if len(lines) == 1:
                return lines, font
        return None

    def fit_line(
        self,
        draw: ImageDraw,
        text: str,
        name: str,
        sizes: Sequence[float],
        max_w: float,
        tracking: float = 0.0,
        max_lines: int = 1,
    ) -> tuple[list[str], FreeTypeFont, int]:
        """Fit ``text`` to ``max_w``, stepping down ``sizes`` until it holds.

        Returns the lines, their font, and their letter-spacing, which scales
        with the size so a stepped-down line keeps the texture of a full-size
        one. Each line budget is tried across the whole scale before the next
        one is allowed: one line at the smallest size reads tighter than two at
        the largest, and every wrapped line is room taken from the title. Only
        text too long for the last size at the last line is elided.
        """
        for budget in range(1, max_lines + 1):
            for fraction in sizes:
                font = self.font(name, fraction)
                spacing = self._spacing(font, tracking)
                lines = self.wrap(draw, text, font, max_w, spacing)
                widest = max(self.measure(draw, line, font, spacing) for line in lines)
                # A word too long to break sits on its own line over the width,
                # so the line count alone doesn't prove it fits.
                if len(lines) <= budget and widest <= max_w:
                    return lines, font, spacing
        font = self.font(name, sizes[-1])
        spacing = self._spacing(font, tracking)
        lines = self.wrap(draw, text, font, max_w, spacing)
        # Elide from everything the kept lines don't reach, not from the line
        # the wrap happened to break there, so the last line fills the width.
        kept = lines[: max_lines - 1]
        rest = " ".join(lines[max_lines - 1 :])
        kept.append(self.truncate(draw, rest, font, max_w, spacing))
        return kept, font, spacing

    def _spacing(self, font: FreeTypeFont, tracking: float) -> int:
        return max(1, round(font.size * tracking)) if tracking else 0
