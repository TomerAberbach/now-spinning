from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .release import Release, Track, TrackRef
from .titles import Title, TitleForm, TitleSearch, normalize, parsed_title, ratio


@dataclass(frozen=True)
class Reading:
    release: Release
    track: Track
    title_similarity: float
    """The titles' agreement, which admits a reading."""
    artist_similarity: float = 0.0
    """The credits' agreement, which ranks a reading."""
    title_form: TitleForm = TitleForm.AS_GIVEN
    """The form of the identification's title that found the track."""
    medley_part: int | None = None
    """Set where the identification's title or the track's is a medley and the other
    one of its parts, which are different performances: which part, counted from the
    medley's start."""
    matched_whole: bool = False
    """Whether what was searched by equals found_as whole, rather than a variant of
    it."""
    found_as: str | None = None
    """The other name of the track's work the track was found by, and None where it was
    found by its title."""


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


@dataclass(frozen=True)
class Query:
    artist: str
    title: str
    duration_ms: int | None = None
    """The identification's duration, where measured, which ranks tracks that tie on
    title."""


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
    The title is searched by each of its forms, and the form scoring highest
    answers, the earlier of two that tie: the title as given fuzzy-matches a
    track named for its qualifier alone, and its base names the track
    exactly.
    """
    artist_q = normalize(query.artist)
    best_readings: tuple[Reading, ...] = ()
    title = Title.parse(query.title)
    for search in title.searches():
        bar = threshold if not best_readings else best_readings[0].title_similarity
        readings = _best(
            releases,
            search,
            artist_q,
            query,
            bar,
            preferred_track_ref,
            live=title.live_base is not None,
        )
        if readings and (
            not best_readings
            or readings[0].title_similarity > best_readings[0].title_similarity + _TIE
        ):
            best_readings = readings
    return best_readings


def _best(
    releases: Sequence[Release],
    search: TitleSearch,
    artist_q: str,
    query: Query,
    threshold: float,
    preferred_track_ref: TrackRef | None,
    *,
    live: bool,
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
            found = _found(search, track, at_least=bar)
            if found is None:
                continue
            found_as, track_title, similarity = found
            if release_sim is None:
                release_sim = (
                    0.0
                    if release.artist is None
                    else artist_similarity(artist_q, normalize(release.artist))
                )
            best_score = max(best_score, similarity)
            scored_readings.append(
                Reading(
                    release=release,
                    track=track,
                    title_similarity=similarity,
                    artist_similarity=_credit_similarity(artist_q, track, release_sim),
                    title_form=search.form,
                    medley_part=search.medley_part(track_title, similarity),
                    matched_whole=search.matches_whole(track_title),
                    found_as=found_as,
                )
            )
    if best_score < threshold:
        return ()
    best_readings = [
        reading
        for reading in scored_readings
        if reading.title_similarity >= best_score - _TIE
    ]
    return _break_tie(
        _live_takes(best_readings) if live else best_readings,
        query,
        preferred_track_ref,
    )


def _live_takes(readings: list[Reading]) -> list[Reading]:
    """Drops the studio takes of a release that has live ones. A live album may list
    its tracks by title alone, so a release with no track called live keeps all."""
    live = [reading for reading in readings if _is_live(reading)]
    releases_with_live = {reading.release.discogs_id for reading in live}
    return live + [
        reading
        for reading in readings
        if reading.release.discogs_id not in releases_with_live
    ]


def _is_live(reading: Reading) -> bool:
    return parsed_title(reading.track.title).live_base is not None


def _found(
    search: TitleSearch, track: Track, *, at_least: float
) -> tuple[str | None, Title, float] | None:
    """The name the track is best found by, its parsed form and the score,
    or None where no name reaches ``at_least``. The title comes first, so
    an other name answers only where it scores higher, and only a name that
    is the artist's alone answers at all."""
    best: tuple[str | None, Title, float] | None = None
    # A name shared with other works is a common word, and would admit them.
    names = (
        None,
        *(
            name.name
            for name in (track.work.names if track.work else ())
            if name.unambiguous
        ),
    )
    for name in names:
        bar = at_least if best is None else best[2] + _TIE
        parsed = parsed_title(track.title if name is None else name)
        similarity = search.similarity(parsed, at_least=bar)
        if similarity >= bar:
            best = (name, parsed, similarity)
    return best


def _credit_similarity(artist_q: str, track: Track, release_sim: float) -> float:
    """The better of the track's own credit and the release's, since the
    identifier may name either."""
    if not track.artists:
        return release_sim
    credited = artist_similarity(artist_q, normalize(", ".join(track.artists)))
    return max(credited, release_sim)


def artist_similarity(na: str, nb: str) -> float:
    """Whole-word containment is a full match: an identification credits every
    featured artist and a release credits the primary alone."""
    ta, tb = _WORD_RE.findall(na), _WORD_RE.findall(nb)
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if short and any(
        long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1)
    ):
        return 1.0
    return ratio(na, nb)


_WORD_RE = re.compile(r"[^\W_]+")


def _break_tie(
    readings: list[Reading],
    query: Query,
    preferred_track_ref: TrackRef | None,
) -> tuple[Reading, ...]:
    """Artist and duration rule readings out, being evidence about the
    performance. ``preferred_track_ref`` and position only order what is left,
    because a prior that is wrong this once must not remove the answer the next
    identification can settle on."""
    best_artist = max(reading.artist_similarity for reading in readings)
    credited_readings = [
        reading
        for reading in readings
        if reading.artist_similarity >= best_artist - _TIE
    ]
    return _ranked(credited_readings, query, preferred_track_ref)


_TIE = 1e-6
"""Readings within this of the best similarity tie with it."""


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
                reading.release.track_ref(reading.track) != preferred_track_ref
            )
        )
    return _one_per_release(_by_duration(ordered_readings, query.duration_ms))


def _position_key(reading: Reading) -> tuple[str, int]:
    return (reading.track.side, reading.track.index)


def _one_per_release(ordered_readings: list[Reading]) -> tuple[Reading, ...]:
    seen_release_ids: set[int] = set()
    readings: list[Reading] = []
    for reading in ordered_readings:
        if reading.release.discogs_id in seen_release_ids:
            continue
        seen_release_ids.add(reading.release.discogs_id)
        readings.append(reading)
    return tuple(readings)


def _by_duration(
    ordered_readings: list[Reading], duration_ms: int | None
) -> list[Reading]:
    # A blank duration is unmeasured rather than distant, so a duration ranks
    # only where every reading has one. A lent length is another pressing's,
    # which the playhead trusts to prove nothing, so it ranks nothing here.
    timed = [
        (reading, track_ms)
        for reading in ordered_readings
        if (track_ms := reading.track.duration_ms) is not None
        and not reading.track.duration_learned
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


_DURATION_AGREEMENT_MS = 20_000
"""Pressings and masters of one performance differ by a few seconds. A different edit
differs by far more."""
