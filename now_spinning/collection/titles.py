from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum


def ratio(na: str, nb: str) -> float:
    # SequenceMatcher scores two empty strings as 1.0.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def similar_titles(a: str, b: str) -> float:
    """Both titles are published ones, so both are scored as tracks rather
    than one as an identification."""
    return best_ratio(Title.parse(a).variants(), Title.parse(b).variants())


class TitleForm(StrEnum):
    """The forms an identification's title is searched by. Each after the
    first is derived from the title, and admits more than the title did."""

    AS_GIVEN = "as_given"
    UNQUALIFIED = "unqualified"
    QUALIFIER = "qualifier"


@dataclass(frozen=True)
class TitleSearch:
    """One form of an identification's title, with the strings it scores
    computed once for every track it is scored against."""

    form: TitleForm
    title: Title
    queries: tuple[str, ...]

    def similarity(self, track: Title, *, at_least: float = 0.0) -> float:
        """``at_least`` is the bar below which the exact figure is not
        needed."""
        candidates = (
            (track.unqualified_text,)
            if self.form is TitleForm.QUALIFIER
            else track.variants()
        )
        return best_ratio(self.queries, candidates, at_least=at_least)

    def matches_whole(self, track: Title) -> bool:
        """Whether one of the strings searched by equals the track's title
        whole, rather than a variant of it. What is learned about a title is
        learned about the whole of it."""
        return track.text in self.queries

    def medley_part(self, track: Title, similarity: float) -> int | None:
        """Where ``similarity`` was reached only because the searched title or
        the track's is a medley and the other one of its parts, which part,
        counted from the medley's start. Every other string the grammar
        derives names the same performance under another spelling, but a medley
        is a longer performance containing the track, so its duration is not the
        track's, and a part after the first starts some way into it."""
        if self.form is TitleForm.QUALIFIER:
            return None
        query = self.title
        if not query.medley_parts and not track.medley_parts:
            return None
        if (
            best_ratio(query.undivided(), track.undivided(), at_least=similarity)
            >= similarity
        ):
            return None
        for medley, other in ((query, track.variants()), (track, self.queries)):
            for part in medley.medley_parts:
                if best_ratio((part,), other, at_least=similarity) >= similarity:
                    return medley_split(medley.text).index(part)
        return None


@dataclass(frozen=True)
class Title:
    text: str
    base: str | None
    """The title without its trailing qualifier, and None where that leaves it
    unchanged."""
    live_base: str | None
    """A live take's title without its live qualifier and any after it, and None for
    any other title."""
    unparenthesized: str | None
    """The title without its parentheses, and None where that leaves it unchanged."""
    qualifiers: tuple[str, ...]
    medley_parts: tuple[str, ...]

    def searches(self) -> tuple[TitleSearch, ...]:
        """The forms the title is searched by, the earlier preferred where
        two score alike. The title as given comes first. Without its
        qualifier comes next, because the base is what the identifier gave
        less what it set off ("Overture - The Phantom Of The Opera" names the
        overture). A live take's base comes after it, where the live qualifier
        isn't the last. A qualifier long enough to be a title of its own comes
        last, scored against a track's ``unqualified_text`` alone, since two
        titles sharing a qualifier share nothing."""
        searches = [TitleSearch(TitleForm.AS_GIVEN, self, self.queries())]
        unqualified = self.unqualified()
        if unqualified is not None:
            searches.append(
                TitleSearch(TitleForm.UNQUALIFIED, unqualified, unqualified.queries())
            )
        if self.live_base not in (None, self.base):
            live_base = Title.parse(self.live_base)
            searches.append(
                TitleSearch(TitleForm.UNQUALIFIED, live_base, live_base.queries())
            )
        named = tuple(
            qualifier
            for qualifier in self.qualifiers
            if len(qualifier.split()) >= _QUALIFIER_TITLE_MIN_WORDS
        )
        if named:
            searches.append(TitleSearch(TitleForm.QUALIFIER, self, named))
        return tuple(searches)

    def queries(self) -> tuple[str, ...]:
        return (
            self.text,
            *self.medley_parts,
            *self.source_works(),
            *self._without_parentheses(),
        )

    def unqualified(self) -> Title | None:
        """Searched after the qualified form, and answers only where it scores
        higher. Without the qualifier, a find on a record with a studio take on
        one side and a live take on the other admits both, so the qualified
        form keeps the live take wherever it names it as well."""
        return None if self.base is None else Title.parse(self.base)

    @classmethod
    def parse(cls, raw: str) -> Title:
        text = _BONUS_LABEL_RE.sub("", normalize(raw))
        qualifiers = list(_PARENTHETICAL_RE.findall(text))
        base: str | None = None
        if trailing_match := _TRAILING_PARENTHETICAL_RE.search(text):
            base = text[: trailing_match.start()].strip()
        elif dashed_match := _TRAILING_DASHED_RE.match(text):
            base = dashed_match.group(1)
            qualifiers.append(dashed_match.group(2))
        if base == "" or base == text:
            base = None
        live_base: str | None = None
        if base is not None:
            live_base = (
                base if _LIVE_RE.match(qualifiers[-1]) else cls.parse(base).live_base
            )
        unparenthesized: str | None = normalize(_PARENTHESES_RE.sub(" ", text))
        if unparenthesized == "" or unparenthesized == text:
            unparenthesized = None
        medley_parts = tuple(
            part for part in medley_split(text) if len(part) >= _MEDLEY_PART_MIN
        )
        return cls(
            text, base, live_base, unparenthesized, tuple(qualifiers), medley_parts
        )

    @property
    def unqualified_text(self) -> str:
        return self.text if self.base is None else self.base

    def variants(self) -> tuple[str, ...]:
        live_base = () if self.live_base is None else (self.live_base,)
        return (*self.undivided(), *self.medley_parts, *live_base)

    def undivided(self) -> tuple[str, ...]:
        """The title as one performance: as given, without its parentheses,
        without its qualifier, and the works a qualifier credits it to. Two
        titles agreeing on one of these are the same performance, whatever
        their medley parts scored."""
        undivided = [self.text, *self._without_parentheses(), *self.source_works()]
        if self.base is not None:
            undivided.append(self.base)
        return tuple(undivided)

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

    def _without_parentheses(self) -> tuple[str, ...]:
        return () if self.unparenthesized is None else (self.unparenthesized,)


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


def medley_split(text: str) -> tuple[str, ...]:
    """The parts of a medley, in order, and nothing where the title is one
    piece. A slash inside parentheses separates qualifiers ("Japanese
    Version / from 'Spirited Away'"), so the split is of the text outside
    them."""
    parts = _MEDLEY_SEPARATOR_RE.split(normalize(_PARENTHETICAL_RE.sub(" ", text)))
    return tuple(parts) if len(parts) >= 2 else ()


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
_PARENTHETICAL_RE = re.compile(r"\(([^)]*)\)")
_PARENTHESES_RE = re.compile(r"[()]")
_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\(([^)]*)\)\s*$")
_LIVE_RE = re.compile(
    r"^(?:recorded )?live(?:$|\W+(?:\d|(?:at|from|in|on|recording|remaster(?:ed)?"
    r"|sessions?|version)\b))"
)
_BONUS_LABEL_RE = re.compile(r"^bonus(?: track)?(?:\s+[-–—]|:)\s+(?=\S)")
_TRAILING_DASHED_RE = re.compile(r"^(.*\S)\s+[-–—]\s+(.+)$")
"""The spaces around the dash and the slash are what separate a qualifier or a medley
part from a hyphenated word or "AC/DC"."""
_MEDLEY_SEPARATOR_RE = re.compile(r"\s+/\s+")


@functools.lru_cache(maxsize=8192)
def normalize(text: str) -> str:
    folded = _without_marks(text.lower().translate(_QUOTE_FORMS))
    return " ".join(_AMPERSAND_RE.sub(" and ", folded).split())


def _without_marks(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


_QUALIFIER_TITLE_MIN_WORDS = 3
"""A qualifier with fewer words is what a dash or parentheses set off ("Live", "Radio
Edit"), and a track named for one ("Reprise") must not match it. One with this many
is as likely the work's own name, which a soundtrack lists as the track ("Main Theme
- Nausicaä Of The Valley Of The Wind")."""

_MEDLEY_PART_MIN = 3
"""Below this a medley part is an "I" or a "Pt" from a title split where it shouldn't
have been."""

_SOURCE_WORK_RE = re.compile(
    r"^from\s+(?:the\s+(?:film|movie|motion picture)\s+)?(.+)$"
)
_QUOTES = "\"'“”‘’«»"


@functools.lru_cache(maxsize=8192)
def parsed_title(raw: str) -> Title:
    return Title.parse(raw)


def base_title(title: str) -> str:
    """``title`` without a trailing parenthetical, as written."""
    return _TRAILING_PARENTHETICAL_RE.sub("", title).strip() or title
