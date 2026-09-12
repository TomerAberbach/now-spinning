from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TypeAlias

from .release import Release, Track, TrackRef
from .titles import Title, normalize, parsed_title, ratio, title_similarity


@dataclass(frozen=True)
class Query:
    """``duration_ms`` is the identified recording's length, where measured,
    and ranks tracks that tie on title."""

    artist: str
    title: str
    duration_ms: int | None = None


@dataclass(frozen=True)
class Reading:
    """``similarity`` is the titles' agreement, which admits a match, and
    ``artist_similarity`` the credits', which ranks one. ``dropped_qualifier``
    marks a match found only once the query's trailing qualifier was dropped."""

    release: Release
    track: Track
    similarity: float
    artist_similarity: float = 0.0
    dropped_qualifier: bool = False


Matches: TypeAlias = tuple[Reading, ...]


@dataclass(frozen=True)
class Readings:
    likeliest: Reading
    alternatives: tuple[Reading, ...] = ()

    @classmethod
    def of(cls, matches: Matches) -> Readings | None:
        if not matches:
            return None
        return cls(likeliest=matches[0], alternatives=matches[1:])

    @property
    def all(self) -> tuple[Reading, ...]:
        return (self.likeliest, *self.alternatives)


_WORD_RE = re.compile(r"[^\W_]+")


def _artist_similarity(na: str, nb: str) -> float:
    """Whole-word containment is a full match: an identification credits every
    featured artist and a release credits the primary alone."""
    ta, tb = _WORD_RE.findall(na), _WORD_RE.findall(nb)
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if short and any(
        long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1)
    ):
        return 1.0
    return ratio(na, nb)


def _credit_similarity(artist_q: str, track: Track, release_sim: float) -> float:
    """The better of the track's own credit and the release's, since the
    identifier may name either."""
    if not track.artists:
        return release_sim
    credited = _artist_similarity(artist_q, normalize(", ".join(track.artists)))
    return max(credited, release_sim)


# Pressings and masters of one recording differ by a few seconds. A different
# edit differs by far more.
_DURATION_AGREEMENT_MS = 20_000


def find(
    releases: Sequence[Release],
    query: Query,
    threshold: float,
    *,
    prefer: TrackRef | None = None,
) -> Matches:
    """One reading per release, likeliest first. Title similarity admits a
    track, then artist agreement, duration agreement, ``prefer`` and tracklist
    position rank it. Empty where nothing clears ``threshold``. The query's
    trailing qualifier is dropped only after the full title matched nothing.
    """
    artist_q = normalize(query.artist)
    title = Title.parse(query.title)
    best = _best(releases, title.queries(), artist_q, query, threshold, prefer)
    if best:
        return best
    unqualified = title.unqualified()
    if unqualified is None:
        return ()
    relaxed = _best(releases, unqualified.queries(), artist_q, query, threshold, prefer)
    return tuple(replace(match, dropped_qualifier=True) for match in relaxed)


def _best(
    releases: Sequence[Release],
    title_qs: tuple[str, ...],
    artist_q: str,
    query: Query,
    threshold: float,
    prefer: TrackRef | None,
) -> Matches:
    scored: list[Reading] = []
    for release in releases:
        release_sim = _artist_similarity(artist_q, normalize(release.artist))
        for track in release.tracks:
            scored.append(
                Reading(
                    release=release,
                    track=track,
                    similarity=title_similarity(title_qs, parsed_title(track.title)),
                    artist_similarity=_credit_similarity(artist_q, track, release_sim),
                )
            )
    if not scored:
        return ()
    best_score = max(match.similarity for match in scored)
    if best_score < threshold:
        return ()
    contenders = [m for m in scored if m.similarity >= best_score - 1e-6]
    return _break_tie(contenders, query, prefer)


def _break_tie(
    contenders: list[Reading],
    query: Query,
    prefer: TrackRef | None,
) -> Matches:
    """Artist and duration rule matches out, being evidence about the
    recording. ``prefer`` and position only order what is left, because a prior
    that is wrong this once must not remove the answer the next identification
    can settle on."""
    best_artist = max(m.artist_similarity for m in contenders)
    matches = [m for m in contenders if m.artist_similarity >= best_artist - 1e-6]
    return _ranked(matches, query, prefer)


def _position_key(match: Reading) -> tuple[str, int]:
    return (match.track.side, match.track.index)


def _ranked(
    contenders: list[Reading],
    query: Query,
    prefer: TrackRef | None,
) -> Matches:
    duration_ms = query.duration_ms
    # A blank duration is unmeasured rather than distant, so a duration ranks
    # only where every contender has one.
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
        ordered.sort(key=lambda match: match.release.ref(match.track) != prefer)
    return _one_per_release(ordered)


def _one_per_release(ordered: list[Reading]) -> Matches:
    seen: set[int] = set()
    readings: list[Reading] = []
    for match in ordered:
        if match.release.discogs_id in seen:
            continue
        seen.add(match.release.discogs_id)
        readings.append(match)
    return tuple(readings)
