"""The collection, as everything that plays a record sees it.

The interface every caller depends on, the fuzzy match that answers it, and
the list-backed implementation the other two wrap. Nothing here knows where
the releases came from; ``discogs.py`` is what fetches them.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Self

from ..identify.identification import Identification
from .release import Release, Track, TrackRef

if TYPE_CHECKING:
    from types import TracebackType


@dataclass(frozen=True)
class Match:
    release: Release
    track: Track
    similarity: float


class Collection(AbstractAsyncContextManager["Collection"], ABC):
    """The records on the shelf, as a session uses them.

    One interface over implementations composed as wrappers: a list-backed
    base, a fetch that replaces the list beneath it while the program runs,
    and an overlay of the durations sessions have measured. A caller depends
    on this and never on which of them it was handed.

    Two invariants hold across all of them. ``match`` answers from
    ``releases``, so a wrapper that changes the releases changes the matching
    with them: a match made against blank durations and patched afterwards is
    a different match. And nothing outside an implementation replaces
    ``releases``; a collection whose membership changed says so by moving
    ``generation``.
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
    ) -> Match | None:
        """The best release/track for an identification.

        ``None`` when nothing clears ``threshold``. ``prefer`` is where local
        tracking has the needle, which an ambiguous fingerprint defers to.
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

    @abstractmethod
    async def __aenter__(self) -> Self:
        """Start whatever runs in the background beneath this collection."""
        ...

    @abstractmethod
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop it, and finish what it had in flight."""
        ...


# -- fuzzy matching ------------------------------------------------------


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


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


# A trailing qualifier like "(Intro)" / "(Reprise)" / "(Live)"; never a
# leading one ("(Don't Fear) The Reaper" must stay intact).
_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\([^)]*\)\s*$")


_PARENTHETICAL_RE = re.compile(r"\(([^)]*)\)")
_SOURCE_WORK_RE = re.compile(
    r"^from\s+(?:the\s+(?:film|movie|motion picture)\s+)?(.+)$"
)
_QUOTES = "\"'“”‘’«»"


def _title_queries(nq: str) -> tuple[str, ...]:
    """A normalized query title, plus any work it credits as its source.

    An identification names a cue and credits the work it comes from ("One Summer's Day
    (Japanese Version / from 'Spirited Away')"), while a soundtrack
    compilation lists the work itself as the track. Only a credit inside a
    qualifier counts, so an ordinary "from" in a title stays part of it.
    """
    queries = [nq]
    for qualifier in _PARENTHETICAL_RE.findall(nq):
        for part in re.split(r"[/;,]", qualifier):
            credit = _SOURCE_WORK_RE.match(part.strip())
            if credit:
                work = credit.group(1).strip(_QUOTES + " ")
                if work:
                    queries.append(work)
    return tuple(queries)


def _title_similarity(queries: tuple[str, ...], title: str) -> float:
    """Similarity of a query's title candidates to a track title.

    A trailing parenthetical variant ("Song (Intro)") also scores against its
    base title; identified metadata often omits the qualifier even when it matched
    the variant recording.
    """
    title_n = _normalize(title)
    candidates = [title_n]
    stripped = _normalize(_TRAILING_PARENTHETICAL_RE.sub("", title))
    if stripped and stripped != title_n:
        candidates.append(stripped)
    return max(_ratio(q, c) for q in queries for c in candidates)


class InMemoryCollection(Collection):
    """A list of releases, matchable. The base every wrapper wraps.

    Nothing here changes: the list is whatever the cache or the fetch
    produced, the generation never moves, and there is no worker to start.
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

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Nothing was started."""

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Match | None:
        """Find the best release/track for an identification.

        Scores each track by the mean of artist similarity and title
        similarity, and returns the best one whose score clears ``threshold``.

        A trailing parenthetical variant ("Song (Intro)") ties its base
        title; identified metadata often omits the qualifier even when it matched
        the variant recording. A work the query credits as its source ("…
        (from 'Spirited Away')") scores as a title of its own, for the
        soundtrack compilation that lists the work as the track. Ties break
        by how close each track's Discogs duration is to the identified
        recording's duration; then agreement with ``prefer``, where local
        tracking has the needle (an ambiguous fingerprint defers to where the
        playhead says we are); then the earliest tracklist position (short variants
        precede their full siblings, and sessions usually start at a side's
        top). The next identification self-corrects a wrong tie-break.
        """
        # The query is constant across the scan; normalize it once.
        artist_q = _normalize(ident.artist)
        title_qs = _title_queries(_normalize(ident.title))
        scored: list[Match] = []  # tracklist order, the tie fallback
        for release in self._releases:
            artist_sim = _artist_similarity(artist_q, _normalize(release.artist))
            for track in release.tracks:
                score = (artist_sim + _title_similarity(title_qs, track.title)) / 2.0
                scored.append(Match(release=release, track=track, similarity=score))
        if not scored:
            return None
        best_score = max(m.similarity for m in scored)
        if best_score < threshold:
            return None
        contenders = [m for m in scored if m.similarity >= best_score - 1e-6]
        return _break_tie(contenders, ident, prefer)


def _break_tie(
    contenders: list[Match],
    ident: Identification,
    prefer: TrackRef | None,
) -> Match:
    """Pick among equal-scored matches: duration proximity, then the caller's
    tracking context, then the earliest tracklist position."""
    duration_ms = ident.duration_ms
    if duration_ms:
        timed = [
            (m, m.track.duration_ms)
            for m in contenders
            if m.track.duration_ms is not None
        ]
        if timed:
            return min(timed, key=lambda pair: abs(pair[1] - duration_ms))[0]
    if prefer is not None:
        for m in contenders:
            if m.release.ref(m.track) == prefer:
                return m
    return contenders[0]
