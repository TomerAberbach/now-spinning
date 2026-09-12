from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

_QUOTE_FORMS = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "ʼ": "'",
        "´": "'",
        "“": '"',
        "”": '"',
    }
)


_AMPERSAND_RE = re.compile(r"\s*&\s*")


def normalize(text: str) -> str:
    folded = _without_marks(text.lower().translate(_QUOTE_FORMS))
    return " ".join(_AMPERSAND_RE.sub(" and ", folded).split())


def _without_marks(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def ratio(na: str, nb: str) -> float:
    # SequenceMatcher scores two empty strings as 1.0.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


_PARENTHETICAL_RE = re.compile(r"\(([^)]*)\)")
_PARENTHESES_RE = re.compile(r"[()]")
_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\(([^)]*)\)\s*$")
# The spaces around the dash and the slash are what separate a qualifier or a
# medley part from a hyphenated word or "AC/DC".
_TRAILING_DASHED_RE = re.compile(r"^(.*\S)\s+[-–—]\s+(.+)$")
_MEDLEY_SEPARATOR_RE = re.compile(r"\s+/\s+")
# Below this a medley part is an "I" or a "Pt" from a title split where it
# shouldn't have been.
_MEDLEY_PART_MIN = 3
_SOURCE_WORK_RE = re.compile(
    r"^from\s+(?:the\s+(?:film|movie|motion picture)\s+)?(.+)$"
)
_QUOTES = "\"'“”‘’«»"


@functools.lru_cache(maxsize=8192)
def parsed_title(raw: str) -> Title:
    return Title.parse(raw)


@dataclass(frozen=True)
class Title:
    """``base`` is the title without its trailing qualifier and
    ``unparenthesized`` without its parentheses, each None where that leaves
    the title unchanged."""

    text: str
    base: str | None
    unparenthesized: str | None
    qualifiers: tuple[str, ...]
    medley_parts: tuple[str, ...]

    @classmethod
    def parse(cls, raw: str) -> Title:
        text = normalize(raw)
        qualifiers = list(_PARENTHETICAL_RE.findall(text))
        base: str | None = None
        if trailing_match := _TRAILING_PARENTHETICAL_RE.search(text):
            base = text[: trailing_match.start()].strip()
        elif dashed_match := _TRAILING_DASHED_RE.match(text):
            base = dashed_match.group(1)
            qualifiers.append(dashed_match.group(2))
        if base == "" or base == text:
            base = None
        unparenthesized: str | None = normalize(_PARENTHESES_RE.sub(" ", text))
        if unparenthesized == "" or unparenthesized == text:
            unparenthesized = None
        parts = _MEDLEY_SEPARATOR_RE.split(text)
        medley_parts = (
            tuple(part for part in parts if len(part) >= _MEDLEY_PART_MIN)
            if len(parts) >= 2
            else ()
        )
        return cls(text, base, unparenthesized, tuple(qualifiers), medley_parts)

    def source_works(self) -> tuple[str, ...]:
        """The works a qualifier credits the title to, which a soundtrack
        compilation lists as the track itself."""
        works: list[str] = []
        for qualifier in self.qualifiers:
            for part in re.split(r"[/;,]", qualifier):
                credit_match = _SOURCE_WORK_RE.match(part.strip())
                if credit_match:
                    work = credit_match.group(1).strip(_QUOTES + " ")
                    if work:
                        works.append(work)
        return tuple(works)

    def queries(self) -> tuple[str, ...]:
        return (
            self.text,
            *self.medley_parts,
            *self.source_works(),
            *self._without_parentheses(),
        )

    def _without_parentheses(self) -> tuple[str, ...]:
        return () if self.unparenthesized is None else (self.unparenthesized,)

    def unqualified(self) -> Title | None:
        """Scored only after the qualified form matched nothing: without the
        qualifier, a record with a studio take on one side and a live take on
        the other matches both."""
        return None if self.base is None else Title.parse(self.base)

    def variants(self) -> tuple[str, ...]:
        variants = [self.text, *self.medley_parts, *self._without_parentheses()]
        if self.base is not None:
            variants.append(self.base)
        return tuple(variants)


def title_similarity(queries: tuple[str, ...], title: Title) -> float:
    return max(ratio(q, v) for q in queries for v in title.variants())


def similar_titles(a: str, b: str) -> float:
    """Both sides are published titles, so both are scored as tracks rather
    than one as an identification."""
    return title_similarity(Title.parse(a).variants(), Title.parse(b))
