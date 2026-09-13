from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .release import Release, Track, TrackRef
from .titles import (
    Title,
    matched_by_medley_part,
    normalize,
    parsed_title,
    ratio,
    title_similarity,
)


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
    marks a match found only once the query's trailing qualifier was dropped.
    ``medley_part`` is set where one side is a medley and the other one of
    its parts, which are different recordings: which part, counted from the
    medley's start."""

    release: Release
    track: Track
    similarity: float
    artist_similarity: float = 0.0
    dropped_qualifier: bool = False
    medley_part: int | None = None


@dataclass(frozen=True)
class Readings:
    likeliest: Reading
    alternatives: tuple[Reading, ...] = ()

    @classmethod
    def of(cls, readings: tuple[Reading, ...]) -> Readings | None:
        if not readings:
            return None
        return cls(likeliest=readings[0], alternatives=readings[1:])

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
    preferred_track_ref: TrackRef | None = None,
) -> tuple[Reading, ...]:
    """One reading per release, likeliest first. Title similarity admits a
    track, then artist agreement, duration agreement, ``preferred_track_ref``
    and tracklist position rank it. Empty where nothing clears ``threshold``.
    The query's trailing qualifier is dropped only after the full title matched
    nothing.
    """
    artist_q = normalize(query.artist)
    title = Title.parse(query.title)
    best_readings = _best(
        releases, title, artist_q, query, threshold, preferred_track_ref
    )
    if best_readings:
        return best_readings
    unqualified = title.unqualified()
    if unqualified is None:
        return ()
    relaxed_readings = _best(
        releases,
        unqualified,
        artist_q,
        query,
        threshold,
        preferred_track_ref,
    )
    return tuple(
        replace(reading, dropped_qualifier=True) for reading in relaxed_readings
    )


# Readings within this of the best similarity tie with it.
_TIE = 1e-6


def _best(
    releases: Sequence[Release],
    title: Title,
    artist_q: str,
    query: Query,
    threshold: float,
    preferred_track_ref: TrackRef | None,
) -> tuple[Reading, ...]:
    """A track is scored only as far as it takes to know whether it can still
    tie the best so far and clear ``threshold``, and its credit only where it
    can, so the readings kept are exactly those a full scoring would keep."""
    scored_readings: list[Reading] = []
    best_score = 0.0
    for release in releases:
        release_sim: float | None = None
        for track in release.tracks:
            bar = max(threshold, best_score) - _TIE
            track_title = parsed_title(track.title)
            similarity = title_similarity(title.queries(), track_title, at_least=bar)
            if similarity < bar:
                continue
            if release_sim is None:
                release_sim = _artist_similarity(artist_q, normalize(release.artist))
            best_score = max(best_score, similarity)
            scored_readings.append(
                Reading(
                    release=release,
                    track=track,
                    similarity=similarity,
                    artist_similarity=_credit_similarity(artist_q, track, release_sim),
                    medley_part=matched_by_medley_part(title, track_title, similarity),
                )
            )
    if best_score < threshold:
        return ()
    best_readings = [
        reading
        for reading in scored_readings
        if reading.similarity >= best_score - _TIE
    ]
    return _break_tie(best_readings, query, preferred_track_ref)


def _break_tie(
    readings: list[Reading],
    query: Query,
    preferred_track_ref: TrackRef | None,
) -> tuple[Reading, ...]:
    """Artist and duration rule readings out, being evidence about the
    recording. ``preferred_track_ref`` and position only order what is left,
    because a prior that is wrong this once must not remove the answer the next
    identification can settle on."""
    best_artist = max(reading.artist_similarity for reading in readings)
    credited_readings = [
        reading
        for reading in readings
        if reading.artist_similarity >= best_artist - _TIE
    ]
    return _ranked(credited_readings, query, preferred_track_ref)


def _position_key(reading: Reading) -> tuple[str, int]:
    return (reading.track.side, reading.track.index)


def _ranked(
    readings: list[Reading],
    query: Query,
    preferred_track_ref: TrackRef | None,
) -> tuple[Reading, ...]:
    """Duration agreement rules readings out and orders what agrees, then
    ``preferred_track_ref`` and position order what duration left tied, and
    each release keeps its first."""
    ordered_readings = sorted(readings, key=_position_key)
    if preferred_track_ref is not None:
        ordered_readings.sort(
            key=lambda reading: (
                reading.release.ref(reading.track) != preferred_track_ref
            )
        )
    return _one_per_release(_by_duration(ordered_readings, query.duration_ms))


def _by_duration(
    ordered_readings: list[Reading], duration_ms: int | None
) -> list[Reading]:
    # A blank duration is unmeasured rather than distant, so a duration ranks
    # only where every reading has one.
    timed = [
        (reading, track_ms)
        for reading in ordered_readings
        if (track_ms := reading.track.duration_ms) is not None
    ]
    if not duration_ms or len(timed) != len(ordered_readings):
        return ordered_readings
    close = [
        (reading, track_ms)
        for reading, track_ms in timed
        if abs(track_ms - duration_ms) <= _DURATION_AGREEMENT_MS
    ]
    if not close:
        return ordered_readings
    # A stable sort, so what duration ties keeps its order.
    by_duration = sorted(close, key=lambda pair: abs(pair[1] - duration_ms))
    return [reading for reading, _ in by_duration]


def _one_per_release(ordered_readings: list[Reading]) -> tuple[Reading, ...]:
    seen_release_ids: set[int] = set()
    readings: list[Reading] = []
    for reading in ordered_readings:
        if reading.release.discogs_id in seen_release_ids:
            continue
        seen_release_ids.add(reading.release.discogs_id)
        readings.append(reading)
    return tuple(readings)
