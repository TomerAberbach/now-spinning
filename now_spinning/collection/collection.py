"""The collection, as everything that plays a record sees it.

The interface every caller depends on, the fuzzy match that answers it, and
the plain list-backed implementation. Nothing here knows where the releases
came from; ``discogs.py`` is what fetches them and ``live.py`` is what keeps
them current.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Self, TypeAlias

from ..identify.identification import Identification
from .release import Release, Track, TrackRef

if TYPE_CHECKING:
    from types import TracebackType


@dataclass(frozen=True)
class Match:
    """An identification paired with the track it names.

    ``similarity`` is how well the titles agree, which is what admits a
    match at all. Artist agreement only ranks matches that already clear
    that bar, so it stays inside the matching.

    ``artist_similarity`` is how well the credit agrees, against the track's
    own where Discogs gives it one and the release's otherwise. It ranks
    matches rather than admitting them, but a match riding the in-collection
    confidence floor is held to it, so it travels with the match.

    ``dropped_qualifier`` marks a match that answered only once the
    identification's trailing qualifier was thrown away. That qualifier is
    what tells one recording of a song from another, so a match made without
    it rests on less than the identification offered.
    """

    release: Release
    track: Track
    similarity: float
    artist_similarity: float = 0.0
    dropped_qualifier: bool = False


# What a search of the shelf turned up, likeliest first. Empty when nothing
# matched; longer than one when the collection cannot yet tell which.
Matches: TypeAlias = tuple[Match, ...]


@dataclass(frozen=True)
class Readings:
    """What an identification could be: at least one release and track.

    The same thing :data:`Matches` holds, once something has been found. A
    search answers with nothing often, and everything downstream of the one
    place that checks was reading the first element on the strength of that
    check having happened somewhere. Holding the likeliest apart from the rest
    is what makes "nothing" unrepresentable here, so a caller that has one of
    these has a release and a track without asking.

    More than one means the collection cannot tell them apart: a song pressed
    on two records that are both on the shelf, or twice on one record. What
    separates them is what plays next.
    """

    likeliest: Match
    alternatives: tuple[Match, ...] = ()

    @classmethod
    def of(cls, matches: Matches) -> Readings | None:
        """Read a search's answer, or None where it found nothing."""
        if not matches:
            return None
        return cls(likeliest=matches[0], alternatives=matches[1:])

    @property
    def all(self) -> tuple[Match, ...]:
        """Every reading, likeliest first."""
        return (self.likeliest, *self.alternatives)


class Collection(AbstractAsyncContextManager["Collection"], ABC):
    """The records on the shelf, as a session uses them.

    Two implementations: a plain list, and the one a running session reads,
    which fetches more and fills blank durations from what sessions have
    measured. A caller depends on this and never on which it was handed.

    Two invariants hold across both. ``match`` answers from ``releases``, so
    anything that changes the releases changes the matching with them: a match
    made against blank durations and patched afterwards is a different match.
    And nothing outside an implementation replaces ``releases``; a collection
    whose membership changed says so by moving ``generation``.
    """

    @property
    @abstractmethod
    def releases(self) -> Sequence[Release]:
        """The releases matching currently runs against."""
        ...

    @property
    @abstractmethod
    def generation(self) -> int:
        """Bumped whenever the membership of ``releases`` is replaced.

        A caller holding an identification nothing matched remembers this
        value and re-matches once it moves.
        """
        ...

    @abstractmethod
    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        """Every release/track an identification could be, likeliest first.

        Empty when nothing clears ``threshold``. More than one when the
        collection cannot tell them apart: a song pressed on two records that
        are both on the shelf, or twice on one record. What separates them is
        what plays next, so they are all returned rather than guessed
        between. ``prefer`` is where local tracking has the needle, which an
        ambiguous fingerprint defers to.
        """
        ...

    @abstractmethod
    def request_additions(self) -> int | None:
        """Ask for the collection's newest additions.

        Returns the generation to wait past: the caller holds its
        identification until ``generation`` moves beyond that, then re-matches.
        ``None`` means nothing will come of the request, so there is nothing
        to hold for. Returns as soon as the request is queued, because the
        caller is the analysis loop and cannot wait on Discogs.

        A generation rather than a yes, because a yes is a promise an
        implementation can make without being able to keep it — and a caller
        told yes holds an identification, and journals that it is holding it,
        for a fetch nobody makes.
        """
        ...

    @abstractmethod
    def request_full_fetch(self) -> None:
        """Ask for a full re-fetch, on top of whatever schedule there is."""
        ...

    @abstractmethod
    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Take a track's measured playing time.

        Returns without waiting for the disk, because the caller is a track
        boundary on the analysis loop.
        """
        ...

    async def __aenter__(self) -> Self:
        """Start whatever runs in the background beneath this collection.

        A collection with nothing running inherits both of these rather than
        writing out the empty pair, the way an event sink does.
        """
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop it, and finish what it had in flight."""


# -- fuzzy matching ------------------------------------------------------


# Typographic quotes and their ASCII equivalents. A title is written with
# whichever its source preferred — "Herman's Habit" against "Herman’s
# Habit" — and the difference is worth 0.07 of similarity on a short title,
# for a character nobody hears.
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


def _normalize(text: str) -> str:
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


def _ratio(na: str, nb: str) -> float:
    """Similarity of two already-normalized strings."""
    # SequenceMatcher scores two empty strings as a perfect 1.0; an empty
    # identification field or untitled track must not produce a false match.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


_WORD_RE = re.compile(r"[^\W_]+")


def _artist_similarity(na: str, nb: str) -> float:
    """Artist similarity of two already-normalized strings.

    An identification credits every featured artist while a Discogs release usually
    credits only the primary, so one string is often a word-level superset
    of the other ("Abhi The Nomad" vs "Abhi The Nomad, Harrison Sands, …").
    Edit distance punishes supersets; whole-word containment is a full match.
    """
    ta, tb = _WORD_RE.findall(na), _WORD_RE.findall(nb)
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if short and any(
        long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1)
    ):
        return 1.0
    return _ratio(na, nb)


def _credit_similarity(artist_q: str, track: Track, release_sim: float) -> float:
    """How well a query's artist agrees with who a track is credited to.

    The better of the track's own credit and the release's. Discogs gives a
    track its own credit exactly where the release credit misleads — a
    soundtrack credited to its composer, each cue to the singers on it — and
    the identifier names the performers. Taking the better of the two also
    covers the reverse, where a track names a guest and the identifier names
    the act.
    """
    if not track.artists:
        return release_sim
    credited = _artist_similarity(artist_q, _normalize(", ".join(track.artists)))
    return max(credited, release_sim)


# How far a track's published duration may sit from the identified
# recording's and still be the same recording. Pressings and masters differ
# by a few seconds; a different edit differs by far more, and a duration that
# far off is not evidence of anything.
_DURATION_AGREEMENT_MS = 20_000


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
def _parsed_title(raw: str) -> _Title:
    """A tracklist title parsed once and kept.

    A match is a pass over every track on the shelf, and an identification
    asks for one per candidate, so the same few hundred titles are otherwise
    re-parsed several times for every record that goes on. A title is a
    string and its parse is a pure function of it.
    """
    return _Title.parse(raw)


@dataclass(frozen=True)
class _Title:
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
    def parse(cls, raw: str) -> _Title:
        text = _normalize(raw)
        qualifiers = list(_PARENTHETICAL_RE.findall(text))
        base: str | None = None
        if trailing := _TRAILING_PARENTHETICAL_RE.search(text):
            base = text[: trailing.start()].strip()
        elif dashed := _TRAILING_DASHED_RE.match(text):
            base = dashed.group(1)
            qualifiers.append(dashed.group(2))
        if base == "" or base == text:
            base = None
        unparenthesized: str | None = _normalize(_PARENTHESES_RE.sub(" ", text))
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

    def unqualified(self) -> _Title | None:
        """The title without its trailing qualifier, if it has one.

        Never scored beside the qualified form, only after it has failed to
        match anything. A qualifier the identification carries is what tells
        one recording of a song from another, so a record with the studio
        take on one side and the live take on the other matches both at
        once without it. But a tracklist may be the side that omits it, and
        then nothing matches at all: "The Faster the Treadmill (EP Version)"
        scores 0.75 against a tracklist's "The Faster The Treadmill...".
        """
        return None if self.base is None else _Title.parse(self.base)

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


def _title_similarity(queries: tuple[str, ...], title: _Title) -> float:
    """How well any of a query's strings scores against any of a track's."""
    return max(_ratio(q, v) for q in queries for v in title.variants())


def similar_titles(a: str, b: str) -> float:
    """How alike two tracklist titles are, from 0 to 1.

    Both sides are titles a release published, rather than an
    identification's guess against one, so neither carries the credited
    source works and featured artists an identification's qualifiers are
    read for. What is left is a title against the same title with a
    trailing qualifier, or as one part of a medley, and those are scored
    the way matching scores them.
    """
    query = _Title.parse(a)
    queries = [query.text, *query.medley_parts]
    if query.base is not None:
        queries.append(query.base)
    return _title_similarity(tuple(queries), _Title.parse(b))


class InMemoryCollection(Collection):
    """A list of releases, matchable, and nothing else.

    Nothing here changes: the list is whatever it was built from, the
    generation never moves, and there is no worker to start.
    """

    def __init__(self, releases: Sequence[Release]):
        self._releases: tuple[Release, ...] = tuple(releases)

    @property
    def releases(self) -> Sequence[Release]:
        return self._releases

    @property
    def generation(self) -> int:
        return 0

    def request_additions(self) -> int | None:
        """Nothing fetches, so nothing would come of asking."""
        return None

    def request_full_fetch(self) -> None:
        """Nothing fetches, so there is nothing to ask for."""

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Nothing here keeps durations."""

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Matches:
        """Find every release/track an identification could be.

        Scores each track by title similarity alone, and returns the best one
        clearing ``threshold``. The title is what names a track; the artist
        chooses between releases that share one.

        Artist agreement is a tie-break rather than half the score because a
        record's two credits disagree constantly. A soundtrack is credited to
        its composer on Discogs and to the singers of each cue by the
        identifier, and a compilation to neither. Averaging the two let an
        exact artist carry a title that matched nothing on the tracklist,
        and sank an exact title whose performers the release doesn't name —
        both observed on one side of one record.

        A trailing parenthetical variant ("Song (Intro)") ties its base
        title; identified metadata often omits the qualifier even when it matched
        the variant recording. A title ties its own spelling without the
        parentheses ("I Got It Bad (And That Ain't Good)"), on either side,
        because the catalogs disagree on them and a near-exact title must not
        lose to another record's exact one. A work the query credits as its source ("…
        (from 'Spirited Away')") scores as a title of its own, for the
        soundtrack compilation that lists the work as the track. Ties break
        by artist agreement, which is what separates two releases sharing a
        title; then by how close each track's Discogs duration is to the
        identified recording's duration; then agreement with ``prefer``, where
        local tracking has the needle (an ambiguous fingerprint defers to where
        the playhead says we are); then the earliest tracklist position (short
        variants precede their full siblings, and sessions usually start at a
        side's top), across every release in the collection and not only
        within one. The next identification self-corrects a wrong tie-break.
        """
        # The query is constant across the scan; parse it once.
        artist_q = _normalize(ident.artist)
        title = _Title.parse(ident.title)
        best = self._best(title.queries(), artist_q, ident, threshold, prefer)
        if best:
            return best
        # Nothing answers to the qualifier the identification carries, so try
        # again without it, for the tracklist that omits or truncates it.
        unqualified = title.unqualified()
        if unqualified is None:
            return ()
        relaxed = self._best(unqualified.queries(), artist_q, ident, threshold, prefer)
        return tuple(replace(match, dropped_qualifier=True) for match in relaxed)

    def _best(
        self,
        title_qs: tuple[str, ...],
        artist_q: str,
        ident: Identification,
        threshold: float,
        prefer: TrackRef | None,
    ) -> Matches:
        """Every track one set of title candidates could name."""
        # Each candidate track, in tracklist order, which is the tie fallback.
        scored: list[Match] = []
        for release in self._releases:
            release_sim = _artist_similarity(artist_q, _normalize(release.artist))
            for track in release.tracks:
                scored.append(
                    Match(
                        release=release,
                        track=track,
                        similarity=_title_similarity(
                            title_qs, _parsed_title(track.title)
                        ),
                        artist_similarity=_credit_similarity(
                            artist_q, track, release_sim
                        ),
                    )
                )
        if not scored:
            return ()
        best_score = max(match.similarity for match in scored)
        if best_score < threshold:
            return ()
        contenders = [m for m in scored if m.similarity >= best_score - 1e-6]
        return _break_tie(contenders, ident, prefer)


def _break_tie(
    contenders: list[Match],
    ident: Identification,
    prefer: TrackRef | None,
) -> Matches:
    """Narrow and rank equal-titled matches.

    Artist agreement and duration rule matches out, because they are evidence
    about the recording. The tracking context and the tracklist position only
    order what is left, because they are priors about where a needle tends to
    be, and a prior that is wrong this once must not remove the right answer
    from what the next identification can settle on.
    """
    best_artist = max(m.artist_similarity for m in contenders)
    matches = [m for m in contenders if m.artist_similarity >= best_artist - 1e-6]
    return _ranked(matches, ident, prefer)


def _position_key(match: Match) -> tuple[str, int]:
    """Order two matches by how early on a record they sit."""
    return (match.track.side, match.track.index)


def _ranked(
    contenders: list[Match],
    ident: Identification,
    prefer: TrackRef | None,
) -> Matches:
    """Rank matches an artist could not separate, likeliest first.

    A duration decides only where every contender published one and the
    closest of them agrees. A measurement ranks only what was measured: a
    track Discogs left blank is unmeasured rather than distant, so ranking by
    duration would hand every tie to whichever release happens to publish
    them — and a record owned twice, on an album and on an EP, has the same
    recording under both, where the album's duration agrees no matter which
    sleeve is on the platter.

    Failing that, where local tracking has the needle. Failing that, the
    earliest position on the record: a side is played from its top, so the
    earlier of two tracks is the more likely one to be under the needle.
    """
    duration_ms = ident.duration_ms
    timed = [(m, d) for m in contenders if (d := m.track.duration_ms) is not None]
    if duration_ms and len(timed) == len(contenders):
        close = [
            (m, d) for m, d in timed if abs(d - duration_ms) <= _DURATION_AGREEMENT_MS
        ]
        if close:
            by_duration = sorted(close, key=lambda pair: abs(pair[1] - duration_ms))
            return tuple(match for match, _ in by_duration)
    ordered = sorted(contenders, key=_position_key)
    if prefer is not None:
        # Stable, so the position order stands within each group.
        ordered.sort(key=lambda match: match.release.ref(match.track) != prefer)
    return _one_per_release(ordered)


def _one_per_release(ordered: list[Match]) -> Matches:
    """The best track on each release the identification could be from.

    A reading answers which record is on the platter, so two tracks of one
    record are one reading and the ranking above has already said which. Two
    tracks of one record tie constantly, because a title variant is scored
    against its base title on purpose: a record with the studio takes on one
    side and the live takes on the other ties every track with its twin, and
    a record listing a cue twice ties those. Holding those apart would leave
    every such record permanently undecided, and undecidable, since no track
    that plays next tells them apart either.
    """
    seen: set[int] = set()
    readings: list[Match] = []
    for match in ordered:
        if match.release.discogs_id in seen:
            continue
        seen.add(match.release.discogs_id)
        readings.append(match)
    return tuple(readings)
