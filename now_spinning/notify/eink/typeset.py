from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

SERIF_DISPLAY = "DMSerifDisplay-Regular.ttf"
SERIF_TEXT = "InstrumentSerif-Regular.ttf"
MONO = "JetBrainsMono-Regular.ttf"
MONO_BOLD = "JetBrainsMono-Bold.ttf"


def shaping_available() -> bool:
    from PIL import features

    return bool(features.check("raqm"))


class _Wrapped(NamedTuple):
    lines: list[str]
    balanced: bool
    overflows: bool
    """Whether a word too long to break sits alone over the width."""


class Typesetter:
    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self._fonts: dict[tuple[str, int], FreeTypeFont] = {}
        self._glyph_widths: dict[tuple[FreeTypeFont, str, str], float] = {}

    @property
    def margin(self) -> int:
        return self.sp(8)

    @property
    def inner_w(self) -> int:
        return self.width - 2 * self.margin

    def sp(self, step: int) -> int:
        return round(self.height * _SPACE[step])

    def caps_beside(
        self, y: float, font: FreeTypeFont, ref_font: FreeTypeFont
    ) -> float:
        """Top y for an all-caps label beside mixed-case text at ``y``: the
        label's cap band centred on the text's x-height band, where most of
        each one's ink is. Fixed sample glyphs keep the label from shifting
        with the strings."""
        return y + self.band_center(ref_font, "x") - self.band_center(font, "H")

    def band_center(self, font: FreeTypeFont, sample: str) -> float:
        _, top, _, bottom = font.getbbox(sample)
        return (top + bottom) / 2

    def block_h(self, lines: list[str], font: FreeTypeFont) -> int:
        return self.line_height(font) * (len(lines) - 1) + self.text_h(font)

    def tracked(
        self,
        draw: ImageDraw,
        xy: tuple[float, float],
        text: str,
        font: FreeTypeFont,
        spacing: float,
    ) -> None:
        x, y = xy
        for ch in text:
            draw.text((x, y), ch, font=font, fill=0)
            x += draw.textlength(ch, font=font) + spacing

    def fit_title(
        self,
        draw: ImageDraw,
        text: str,
        name: str,
        sizes: Sequence[float],
        max_w: float,
        max_h: float,
    ) -> tuple[list[str], FreeTypeFont]:
        """Step down ``sizes`` until the wrapped title fits ``max_h``.

        A title that wraps yields to the next size down if that sets it whole
        on one line. One whose balance was refused has no good break to keep,
        so it may go as far down the scale as one line takes.
        """
        for i, fraction in enumerate(sizes):
            font = self.font(name, fraction)
            lines, balanced, overflows = self._wrap_balanced(draw, text, font, max_w)
            if not overflows and self.h_to_descender(lines, font) <= max_h:
                if len(lines) > 1:
                    steps = 1 if balanced else len(sizes)
                    whole = self._single_line_below(
                        draw, text, name, sizes[i + 1 : i + 1 + steps], max_w
                    )
                    if whole is not None:
                        return whole
                return lines, font
        return self._cut_title(draw, text, self.font(name, sizes[-1]), max_w, max_h)

    def h_to_descender(self, lines: list[str], font: FreeTypeFont) -> int:
        """A fixed descender, not the last line's own ink, so the space below
        a title is the same whether or not it ends in one."""
        if not lines:
            return 0
        return self.line_height(font) * len(lines) + self.descender(font)

    def descender(self, font: FreeTypeFont) -> int:
        return round(font.getbbox("Hg")[3]) - self.line_height(font)

    def _single_line_below(
        self,
        draw: ImageDraw,
        text: str,
        name: str,
        sizes: Sequence[float],
        max_w: float,
    ) -> tuple[list[str], FreeTypeFont] | None:
        for fraction in sizes:
            font = self.font(name, fraction)
            lines, _, overflows = self._wrap_balanced(draw, text, font, max_w)
            if len(lines) == 1 and not overflows:
                return lines, font
        return None

    def _cut_title(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        max_h: float,
    ) -> tuple[list[str], FreeTypeFont]:
        lines = self.wrap(draw, text, font, max_w)
        keep = max(1, int(max_h // self.line_height(font)))
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = self.truncate(draw, lines[-1], font, max_w)
        return lines, font

    def line_height(self, font: FreeTypeFont) -> int:
        """Below ``text_h``, which measures a descender and an accent most
        lines lack."""
        return round(self.text_h(font) * 0.86)

    def text_h(self, font: FreeTypeFont) -> int:
        bbox = font.getbbox("AgÉ")
        return round(bbox[3] - bbox[1])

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
        """At least one line, so an empty text sets as one empty line."""
        for budget in range(1, max_lines + 1):
            for fraction in sizes:
                font = self.font(name, fraction)
                spacing = self._spacing(font, tracking)
                lines, _, overflows = self._wrap_balanced(
                    draw, text, font, max_w, spacing
                )
                if len(lines) <= budget and not overflows:
                    return lines or [""], font, spacing
        font = self.font(name, sizes[-1])
        spacing = self._spacing(font, tracking)
        return (
            self._cut_line(draw, text, font, max_w, spacing, max_lines),
            font,
            spacing,
        )

    def _cut_line(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float,
        max_lines: int,
    ) -> list[str]:
        lines = self.wrap(draw, text, font, max_w, spacing)
        if len(lines) <= max_lines:
            return lines
        # Elided from everything past the kept lines, not from the line the
        # wrap broke there, so the last line fills the width.
        kept = lines[: max_lines - 1]
        rest = " ".join(lines[max_lines - 1 :])
        kept.append(self.truncate(draw, rest, font, max_w, spacing))
        return kept

    def font(self, name: str, fraction: float) -> FreeTypeFont:
        px = max(10, round(self.height * fraction))
        cached_font = self._fonts.get((name, px))
        if cached_font is not None:
            return cached_font
        from PIL import ImageFont

        # Pinned: the bundled faces keep their kerning in GPOS, which only Raqm
        # reads, and Pillow falls back to basic layout without a word.
        layout = ImageFont.Layout.RAQM
        try:
            font = ImageFont.truetype(str(_FONT_DIR / name), px, layout_engine=layout)
        except OSError:
            font = cast("FreeTypeFont", ImageFont.load_default(px))
        self._fonts[(name, px)] = font
        return font

    def wrap(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> list[str]:
        """Wrap to ``max_w`` with the lines evened out, as CSS's ``text-wrap:
        balance`` does: the column is narrowed until one more line would be
        needed. No line is wider than ``max_w``: a word that is gets elided."""
        # A word too long to break sits alone on its line, so eliding it
        # leaves every other line where it was.
        return [
            line
            if self.measure(draw, line, font, spacing) <= max_w
            else self.truncate(draw, line, font, max_w, spacing)
            for line in self._wrap_balanced(draw, text, font, max_w, spacing).lines
        ]

    def _wrap_balanced(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> _Wrapped:
        lines, balanced = self._balance(draw, text, font, max_w, spacing)
        overflows = any(
            self.measure(draw, line, font, spacing) > max_w for line in lines
        )
        return _Wrapped(lines, balanced, overflows)

    def _balance(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float,
    ) -> tuple[list[str], bool]:
        greedy_lines = self._wrap_greedy(draw, text, font, max_w, spacing)
        if len(greedy_lines) < 2:
            return greedy_lines, True
        holds, breaks = max_w, 0.0
        while holds - breaks > 1:
            trial = (holds + breaks) / 2
            if len(self._wrap_greedy(draw, text, font, trial, spacing)) <= len(
                greedy_lines
            ):
                holds = trial
            else:
                breaks = trial
        balanced_lines = self._wrap_greedy(draw, text, font, holds, spacing)
        widths = [self.measure(draw, line, font, spacing) for line in balanced_lines]
        if widths[0] < max(widths) * BALANCE_MIN_FIRST_LINE:
            return greedy_lines, False
        return balanced_lines, True

    def _wrap_greedy(
        self,
        draw: ImageDraw,
        text: str,
        font: FreeTypeFont,
        max_w: float,
        spacing: float = 0,
    ) -> list[str]:
        """Gaps between words are kept as written, so a padded separator keeps
        its padding."""
        words = re.split(r"(\s+)", text.strip())
        lines: list[str] = []
        current = words[0] if words else ""
        for gap, word in zip(words[1::2], words[2::2], strict=True):
            trial = f"{current}{gap}{word}"
            if self.measure(draw, trial, font, spacing) <= max_w:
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
        while text and self.measure(draw, text + "…", font, spacing) > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def measure(
        self, draw: ImageDraw, text: str, font: FreeTypeFont, spacing: float
    ) -> float:
        if not spacing:
            return draw.textlength(text, font=font)
        return self.tracked_w(draw, text, font, spacing)

    def tracked_w(
        self, draw: ImageDraw, text: str, font: FreeTypeFont, spacing: float
    ) -> float:
        return sum(self._glyph_w(draw, ch, font) + spacing for ch in text) - spacing

    def _glyph_w(self, draw: ImageDraw, ch: str, font: FreeTypeFont) -> float:
        key = (font, draw.mode, ch)
        width = self._glyph_widths.get(key)
        if width is None:
            width = self._glyph_widths[key] = draw.textlength(ch, font=font)
        return width

    def _spacing(self, font: FreeTypeFont, tracking: float) -> int:
        return max(1, round(font.size * tracking)) if tracking else 0


_SPACE = (0.0, 0.013, 0.026, 0.039, 0.052, 0.065, 0.078, 0.091, 0.104)
"""Steps as fractions of panel height, so a step is one distance on both axes."""

_FONT_DIR = Path(__file__).parent / "fonts"

BALANCE_MIN_FIRST_LINE = 2 / 3
"""Below this the balanced first line reads as an orphan and the greedy split looks
better."""
