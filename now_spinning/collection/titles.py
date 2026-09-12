"""What a title is, once matching has read it.

The normalization both catalogues are folded through, the grammar of a
title (its trailing qualifier, its medley parts, the work a qualifier
credits it to), and the similarity of two titles. Nothing here knows what a
release or a shelf is, so a question about two titles alone, such as whether
two records share a piece, is answered here without a collection.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

# Typographic quotes and their ASCII equivalents. A title is written with
# whichever its source preferred, "Herman's Habit" against "Herman’s Habit",
# and the difference is worth 0.07 of similarity on a short title, for a
# character nobody hears.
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


# An ampersand and the word it stands for are the same credit, and the two
# catalogues pick differently: "Simon & Garfunkel" against "Simon and
# Garfunkel" scored 0.889 before this, on a character nobody hears.
_AMPERSAND_RE = re.compile(r"\s*&\s*")


def normalize(text: str) -> str:
    """``text`` folded the way both catalogues are folded before scoring."""
    folded = _without_marks(text.lower().translate(_QUOTE_FORMS))
    return " ".join(_AMPERSAND_RE.sub(" and ", folded).split())


def _without_marks(text: str) -> str:
    """``text`` with its combining accents dropped.

    One catalogue writes "Beyoncé" and the other "Beyonce", which scored
    0.857. Decomposition reaches the accents and not the letters that are
    their own character (ø, ł, ß), so this folds most of the difference
    rather than all of it, and both sides are folded the same way.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def ratio(na: str, nb: str) -> float:
    """Similarity of two already-normalized strings."""
    # SequenceMatcher scores two empty strings as a perfect 1.0; an empty
    # identification field or untitled track must not produce a false match.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


# The grammar of a title, parsed once. A qualifier is a parenthetical
# anywhere ("Song (Live)"), or a segment set off by a spaced dash at the end
# ("Song - from 'A Film'"); the spaces are what make the dash a separator
# rather than part of a hyphenated word. Only a trailing qualifier is ever
# stripped: "(Don't Fear) The Reaper" must stay intact. A medley joins its
# parts with a spaced slash, on both Discogs ("Epilogue / The End") and the
# identifier ("It's Over / Engagement Party"), and the spaces are again what
# keep "AC/DC" and "9/11" whole.
_PARENTHETICAL_RE = re.compile(r"\(([^)]*)\)")
_PARENTHESES_RE = re.compile(r"[()]")
_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\(([^)]*)\)\s*$")
_TRAILING_DASHED_RE = re.compile(r"^(.*\S)\s+[-–—]\s+(.+)$")
_MEDLEY_SEPARATOR_RE = re.compile(r"\s+/\s+")
# Below this a medley part is too generic to match on: an "I" or a "Pt" from
# a title split somewhere it shouldn't have been.
_MEDLEY_PART_MIN = 3
_SOURCE_WORK_RE = re.compile(
    r"^from\s+(?:the\s+(?:film|movie|motion picture)\s+)?(.+)$"
)
_QUOTES = "\"'“”‘’«»"


@functools.lru_cache(maxsize=8192)
def parsed_title(raw: str) -> Title:
    """A tracklist title parsed once and kept.

    A match is a pass over every track on the shelf, and an identification
    asks for one per candidate, so the same few hundred titles are otherwise
    re-parsed several times for every record that goes on. A title is a
    string and its parse is a pure function of it.
    """
    return Title.parse(raw)


@dataclass(frozen=True)
class Title:
    """A title read once for everything matching asks of it.

    Every consumer reads the parsed value rather than the string, so a
    qualifier syntax is recognized in one place and reaches all of them:
    the relaxed pass that drops a qualifier, the source works a qualifier
    credits, and the variants a tracklist title answers to.
    """

    text: str  # normalized, whole
    # The title without its trailing qualifier, where it has one. What a
    # tracklist that omits or truncates the qualifier lists.
    base: str | None
    # The title with its parentheses removed and their contents kept, where
    # it has any: what the other catalog writes when the parenthetical is
    # part of the title rather than a qualifier.
    unparenthesized: str | None
    qualifiers: tuple[str, ...]
    medley_parts: tuple[str, ...]

    @classmethod
    def parse(cls, raw: str) -> Title:
        text = normalize(raw)
        qualifiers = list(_PARENTHETICAL_RE.findall(text))
        base: str | None = None
        if trailing := _TRAILING_PARENTHETICAL_RE.search(text):
            base = text[: trailing.start()].strip()
        elif dashed := _TRAILING_DASHED_RE.match(text):
            base = dashed.group(1)
            qualifiers.append(dashed.group(2))
        if base == "" or base == text:
            base = None
        unparenthesized: str | None = normalize(_PARENTHESES_RE.sub(" ", text))
        if unparenthesized == "" or unparenthesized == text:
            unparenthesized = None
        parts = _MEDLEY_SEPARATOR_RE.split(text)
        medley = (
            tuple(part for part in parts if len(part) >= _MEDLEY_PART_MIN)
            if len(parts) >= 2
            else ()
        )
        return cls(text, base, unparenthesized, tuple(qualifiers), medley)

    def source_works(self) -> tuple[str, ...]:
        """The works a qualifier credits the title to.

        An identification names a cue and credits the work it comes from
        ("One Summer's Day (Japanese Version / from 'Spirited Away')"),
        while a soundtrack compilation lists the work itself as the track.
        Only a credit that is itself a qualifier counts, so an ordinary
        "from" in a title stays part of it, and "(Live from Wembley)" names
        a venue rather than a work.
        """
        works: list[str] = []
        for qualifier in self.qualifiers:
            for part in re.split(r"[/;,]", qualifier):
                credit = _SOURCE_WORK_RE.match(part.strip())
                if credit:
                    work = credit.group(1).strip(_QUOTES + " ")
                    if work:
                        works.append(work)
        return tuple(works)

    def queries(self) -> tuple[str, ...]:
        """Every string this title could name a track by, as a query."""
        return (
            self.text,
            *self.medley_parts,
            *self.source_works(),
            *self._without_parentheses(),
        )

    def _without_parentheses(self) -> tuple[str, ...]:
        """The title with its parentheses dropped, where that changes it.

        A parenthetical that is part of the title ("I Got It Bad (And That
        Ain't Good)") is written without the parentheses by half the
        catalogs, and a title scored against one that differs only there
        falls a few hundredths short of an exact match. That is enough to
        lose to another record's exact spelling of the same title before
        artist agreement is ever consulted, so both spellings answer alike.
        """
        return () if self.unparenthesized is None else (self.unparenthesized,)

    def unqualified(self) -> Title | None:
        """The title without its trailing qualifier, if it has one.

        Never scored beside the qualified form, only after it has failed to
        match anything. A qualifier the identification carries is what tells
        one recording of a song from another, so a record with the studio
        take on one side and the live take on the other matches both at
        once without it. But a tracklist may be the side that omits it, and
        then nothing matches at all: "The Faster the Treadmill (EP Version)"
        scores 0.75 against a tracklist's "The Faster The Treadmill...".
        """
        return None if self.base is None else Title.parse(self.base)

    def variants(self) -> tuple[str, ...]:
        """Every string a query may score against when this is the track.

        A trailing qualifier ("Song (Intro)") also answers to its base
        title, because identified metadata often omits the qualifier even
        when it matched the variant recording. A medley answers to each of
        its parts, since either side may name it by one part alone.
        """
        variants = [self.text, *self.medley_parts, *self._without_parentheses()]
        if self.base is not None:
            variants.append(self.base)
        return tuple(variants)


def title_similarity(queries: tuple[str, ...], title: Title) -> float:
    """How well any of a query's strings scores against any of a track's."""
    return max(ratio(q, v) for q in queries for v in title.variants())


def similar_titles(a: str, b: str) -> float:
    """How alike two tracklist titles are, from 0 to 1.

    Both sides are titles a release published, rather than an
    identification's guess against one, so neither carries the credited
    source works and featured artists an identification's qualifiers are
    read for. What is left is a title against the same title with a
    trailing qualifier, or as one part of a medley, and those are scored
    the way matching scores them.
    """
    query = Title.parse(a)
    queries = [query.text, *query.medley_parts]
    if query.base is not None:
        queries.append(query.base)
    return title_similarity(tuple(queries), Title.parse(b))
