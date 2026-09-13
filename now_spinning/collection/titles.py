from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Iterable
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


@functools.lru_cache(maxsize=8192)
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


def best_ratio(
    queries: Iterable[str], candidates: Iterable[str], *, at_least: float = 0.0
) -> float:
    """The best ``ratio`` over every query and candidate pair, where any pair
    reaches ``at_least``, and otherwise a value below it. A pair is scored
    only where its cheap upper bounds leave it able to beat the best so far,
    so the answer is exact wherever it reaches ``at_least`` and the rest of
    the pairs are never scored."""
    best = 0.0
    matcher: SequenceMatcher[str] = SequenceMatcher()
    for candidate in candidates:
        if not candidate:
            continue
        matcher.set_seq2(candidate)
        for query in queries:
            if not query:
                continue
            matcher.set_seq1(query)
            if _cannot_beat(matcher, best, at_least):
                continue
            best = max(best, matcher.ratio())
    return best


def _cannot_beat(matcher: SequenceMatcher[str], best: float, at_least: float) -> bool:
    # Each bound is an upper bound on ratio(), and each is cheaper than the
    # one after it. A pair bounded at the best so far cannot raise it, and one
    # bounded under the bar can still reach the bar only by equalling it.
    for bound in (matcher.real_quick_ratio, matcher.quick_ratio):
        if (upper := bound()) <= best or upper < at_least:
            return True
    return False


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
        medley_parts = tuple(
            part for part in medley_split(text) if len(part) >= _MEDLEY_PART_MIN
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

    def undivided(self) -> tuple[str, ...]:
        """The title as one recording: as given, without its parentheses,
        without its qualifier, and the works a qualifier credits it to. Two
        titles agreeing on one of these are the same recording, whatever
        their medley parts scored."""
        undivided = [self.text, *self._without_parentheses(), *self.source_works()]
        if self.base is not None:
            undivided.append(self.base)
        return tuple(undivided)

    def variants(self) -> tuple[str, ...]:
        return (*self.undivided(), *self.medley_parts)


def title_similarity(
    queries: tuple[str, ...], title: Title, *, at_least: float = 0.0
) -> float:
    """``at_least`` is the bar below which the exact figure is not needed."""
    return best_ratio(queries, title.variants(), at_least=at_least)


def medley_split(text: str) -> tuple[str, ...]:
    """The parts of a medley, in order, and nothing where the title is one
    piece. A slash inside parentheses separates qualifiers ("Japanese
    Version / from 'Spirited Away'"), so the split is of the text outside
    them."""
    parts = _MEDLEY_SEPARATOR_RE.split(normalize(_PARENTHETICAL_RE.sub(" ", text)))
    return tuple(parts) if len(parts) >= 2 else ()


def matched_by_medley_part(query: Title, title: Title, similarity: float) -> int | None:
    """Where ``similarity`` was reached only because one side is a medley
    and the other one of its parts, which part, counted from the medley's
    start. Every other string the grammar derives names the same recording
    under another spelling, but a medley is a longer recording containing
    the track, so its length is not the track's, and a part after the first
    starts some way into it."""
    if not query.medley_parts and not title.medley_parts:
        return None
    if (
        best_ratio(query.undivided(), title.undivided(), at_least=similarity)
        >= similarity
    ):
        return None
    for medley, other in ((query, title.variants()), (title, query.queries())):
        for part in medley.medley_parts:
            if best_ratio((part,), other, at_least=similarity) >= similarity:
                return medley_split(medley.text).index(part)
    return None


def similar_titles(a: str, b: str) -> float:
    """Both sides are published titles, so both are scored as tracks rather
    than one as an identification."""
    return title_similarity(Title.parse(a).variants(), Title.parse(b))
