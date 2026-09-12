"""The fuzzy match: what a search of the shelf asks, and what it finds.

A :class:`Query` is what an identification comes down to once the shelf is
asked about it, so nothing here knows what an identifier is. :func:`find`
scores every track of every release against it and answers a
:data:`Matches`, one reading per release, likeliest first. Both collection
implementations delegate to it, so a collection is a list of releases and a
policy for keeping it, and matching is one function over the list.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TypeAlias

from .release import Release, Track, TrackRef
from .titles import Title, normalize, parsed_title, ratio, title_similarity


@dataclass(frozen=True)
class Query:
    """What the shelf is asked about: a recording, by name and length.

    ``duration_ms`` is the identified recording's length, where the
    identifier measured one. It ranks tracks that tie on title, so a pressing
    listing two takes of one song is read as the take whose duration agrees.
    """

    artist: str
    title: str
    duration_ms: int | None = None


@dataclass(frozen=True)
class Match:
    """A query paired with the track it names.

    ``similarity`` is how well the titles agree, which is what admits a
    match at all. Artist agreement only ranks matches that already clear
    that bar, so it stays inside the matching.

    ``artist_similarity`` is how well the credit agrees, against the track's
    own where Discogs gives it one and the release's otherwise. It ranks
    matches rather than admitting them, but a match riding the in-collection
    confidence floor is held to it, so it is kept on the match.

    ``dropped_qualifier`` marks a match that answered only once the
    query's trailing qualifier was thrown away. That qualifier is what tells
    one recording of a song from another, so a match made without it rests
    on less than the identification offered.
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


_WORD_RE = re.compile(r"[^\W_]+")


def _artist_similarity(na: str, nb: str) -> float:
    """Artist similarity of two already-normalized strings.

    An identification credits every featured artist while a Discogs release
    usually credits only the primary, so one string is often a word-level
    superset of the other ("Abhi The Nomad" vs "Abhi The Nomad, Harrison
    Sands, …"). Edit distance punishes supersets; whole-word containment is a
    full match.
    """
    ta, tb = _WORD_RE.findall(na), _WORD_RE.findall(nb)
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if short and any(
        long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1)
    ):
        return 1.0
    return ratio(na, nb)


def _credit_similarity(artist_q: str, track: Track, release_sim: float) -> float:
    """How well a query's artist agrees with who a track is credited to.

    The better of the track's own credit and the release's. Discogs gives a
    track its own credit exactly where the release credit misleads, as on a
    soundtrack credited to its composer with each cue credited to the singers
    on it, and the identifier names the performers. Taking the better of the
    two also covers the reverse, where a track names a guest and the
    identifier names the act.
    """
    if not track.artists:
        return release_sim
    credited = _artist_similarity(artist_q, normalize(", ".join(track.artists)))
    return max(credited, release_sim)


# How far a track's published duration may sit from the identified
# recording's and still be the same recording. Pressings and masters differ
# by a few seconds; a different edit differs by far more, and a duration that
# far off is not evidence of anything.
_DURATION_AGREEMENT_MS = 20_000


def find(
    releases: Sequence[Release],
    query: Query,
    threshold: float,
    *,
    prefer: TrackRef | None = None,
) -> Matches:
    """Every release/track a query could be, likeliest first.

    Scores each track by title similarity alone, and returns the best ones
    clearing ``threshold``. The title is what names a track; the artist
    chooses between releases that share one.

    Artist agreement is a tie-break rather than half the score because a
    record's two credits disagree constantly. A soundtrack is credited to
    its composer on Discogs and to the singers of each cue by the
    identifier, and a compilation to neither. Averaging the two let an
    exact artist carry a title that matched nothing on the tracklist, and
    sank an exact title whose performers the release doesn't name, both
    observed on one side of one record.

    A trailing parenthetical variant ("Song (Intro)") ties its base title;
    identified metadata often omits the qualifier even when it matched the
    variant recording. A title ties its own spelling without the parentheses
    ("I Got It Bad (And That Ain't Good)"), on either side, because the
    catalogs disagree on them and a near-exact title must not lose to
    another record's exact one. A work the query credits as its source ("…
    (from 'Spirited Away')") scores as a title of its own, for the
    soundtrack compilation that lists the work as the track. Ties break by
    artist agreement, which is what separates two releases sharing a title;
    then by how close each track's Discogs duration is to the identified
    recording's duration; then agreement with ``prefer``, where local
    tracking has the needle (an ambiguous fingerprint defers to where the
    playhead says we are); then the earliest tracklist position (short
    variants precede their full siblings, and sessions usually start at a
    side's top), across every release in the collection and not only within
    one. The next identification self-corrects a wrong tie-break.

    Empty when nothing clears ``threshold``. More than one when the
    collection cannot tell them apart: a song pressed on two records that
    are both on the shelf. What separates them is what plays next, so they
    are all returned rather than guessed between.
    """
    # The query is constant across the scan; parse it once.
    artist_q = normalize(query.artist)
    title = Title.parse(query.title)
    best = _best(releases, title.queries(), artist_q, query, threshold, prefer)
    if best:
        return best
    # Nothing answers to the qualifier the query carries, so try again
    # without it, for the tracklist that omits or truncates it.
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
    """Every track one set of title candidates could name."""
    # Each candidate track, in tracklist order, which is the tie fallback.
    scored: list[Match] = []
    for release in releases:
        release_sim = _artist_similarity(artist_q, normalize(release.artist))
        for track in release.tracks:
            scored.append(
                Match(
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
    contenders: list[Match],
    query: Query,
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
    return _ranked(matches, query, prefer)


def _position_key(match: Match) -> tuple[str, int]:
    """Order two matches by how early on a record they sit."""
    return (match.track.side, match.track.index)


def _ranked(
    contenders: list[Match],
    query: Query,
    prefer: TrackRef | None,
) -> Matches:
    """Rank matches an artist could not separate, likeliest first.

    A duration decides only where every contender published one and the
    closest of them agrees. A measurement ranks only what was measured: a
    track Discogs left blank is unmeasured rather than distant, so ranking by
    duration would hand every tie to whichever release happens to publish
    them. A record owned twice, on an album and on an EP, has the same
    recording under both, where the album's duration agrees no matter which
    sleeve is on the platter.

    Failing that, where local tracking has the needle. Failing that, the
    earliest position on the record: a side is played from its top, so the
    earlier of two tracks is the more likely one to be under the needle.
    """
    duration_ms = query.duration_ms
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
    """The best track on each release the query could be from.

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
