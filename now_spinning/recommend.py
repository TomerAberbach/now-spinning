"""What to put on next, ranked.

One question: of the records on the shelf, which has gone longest unplayed
among those like the one that just finished. The answer is a whole ordering
rather than a single record, so a caller can take one for a panel or print
several for a person.

Nothing here reads a file, a clock or a collection. It takes the releases,
the history read back, and the record just played, and it is a pure
function of those, so an ordering can be checked against a real history
offline the way matching can (``scripts/recommend``).

**Every record is scored, and none is excluded.** Filtering to the records
sharing a style with what just played sounds right and is not: across the
collection this was built against, 49 records have 38 distinct styles at a
median of 2 each, and 15 of those styles are on one record alone. A filter
leaves such a record with no candidates at all, where a score leaves it with
a worse suggestion, which is the better failure.

**What plays at this hour is the last word.** Two records equally overdue
and equally like what just finished are separated by which of them suits
the time of day, measured from the history itself: the tags that turn up in
what has been played around this hour before. It decides nothing until the
history has months in it, which is why it sits below everything else.

**Rarity is what makes a shared tag mean anything.** Sharing Rock, which 28
of those 49 records have, says almost nothing; sharing Neo Soul, which 3
have, says a great deal. So a tag is weighted by how rare it is in the
collection itself, and genres and styles are weighted the same way rather
than being ranked against each other: what separates them is granularity,
and rarity measures that directly.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .collection.release import Release
from .history import History

# How far either side of the current hour still counts as "this time of
# day". Wide enough that an evening record played at nine speaks for one
# suggested at seven, narrow enough that it says nothing about a Sunday
# morning.
_HOUR_WINDOW = 3

# What an unrated record is worth beside a rated one. Discogs ratings run 1
# to 5 and about half this collection has one, so ranking the unrated
# last would bury half the shelf under every 1-star record. Unrated means no
# opinion, which belongs above a record its owner rated middling and below
# one they rated highly.
_UNRATED = 3.5


@dataclass(frozen=True)
class Seen:
    """The history saw the record go on, last at ``at``."""

    at: datetime


@dataclass(frozen=True)
class Unseen:
    """The history has not seen the record go on since ``since``.

    A record owned before the history began was played at some unknown
    moment before then, or never, and nothing here can tell those apart. A
    record added after it began cannot have been played before it was
    owned. Either way ``since`` is the later of the two moments, which is
    the most recent one still consistent with the record having played
    while nothing was watching.
    """

    since: datetime


@dataclass(frozen=True)
class Undated:
    """Nothing bounds when the record last played: no history, and no
    record of when it came home."""


# When a record last played, as far as anything knows.
LastPlayed = Seen | Unseen | Undated


@dataclass(frozen=True)
class Suggestion:
    """One record, and what put it where it is in the ordering."""

    release: Release
    last_played: LastPlayed
    # How like the record just played this one is, by the weighted tags they
    # share. Zero for a record sharing nothing with it.
    affinity: float
    shared: tuple[str, ...]
    # How much of what usually plays at this hour this record is like, from
    # 0 to 1. Zero where the history holds nothing from this time of day,
    # which is most of it until the history has months in it.
    fits_hour: float = 0.0
    # Suggested recently enough that suggesting it again would be nagging.
    # Held behind everything else rather than dropped, so a shelf where every
    # record has been put forward lately still answers.
    held_back: bool = False


def rank(
    releases: Sequence[Release],
    history: History,
    *,
    just_played: Release | None = None,
    seed: str = "",
    now: datetime | None = None,
    repeat_after: timedelta = timedelta(0),
) -> list[Suggestion]:
    """The whole shelf, likeliest first.

    ``just_played`` is the record that has just finished, which is what
    affinity is measured against and the one record left out of the answer.
    None ranks by the history alone, which is what a caller asking "what
    now" without having played anything gets.

    ``seed`` decides the order among records nothing else separates. Passing
    the date keeps a suggestion stable through an evening and moves it the
    next day, where a fixed order would suggest the same record every night
    until someone gave in and played it.

    ``repeat_after`` holds back a record suggested more recently than that,
    which is what stops a record nobody wants from being suggested forever:
    declining a suggestion changes nothing about when the record last
    played, so nothing else about it moves. Zero holds back nothing.

    ``now`` also decides what time of day it is, in whatever zone it
    is in. What has been played around this hour before is the last thing
    to separate two records, and the only signal here that is about the
    listener rather than the records.
    """
    weights = _weights(releases)
    hour = _this_hour(releases, history, now)
    tags: frozenset[str] = (
        _tags(just_played) if just_played is not None else frozenset()
    )
    stale = None if now is None else now - repeat_after
    suggestions = [
        _suggestion(release, history, tags, weights, stale, hour)
        for release in releases
        if just_played is None or release.discogs_id != just_played.discogs_id
    ]
    return sorted(suggestions, key=lambda s: _order(s, seed))


def _suggestion(
    release: Release,
    history: History,
    against: frozenset[str],
    weights: dict[str, float],
    stale: datetime | None,
    hour: Mapping[str, float],
) -> Suggestion:
    tags = _tags(release)
    shared = tuple(sorted(tags & against))
    seen = history.last_played(release.discogs_id)
    suggested = history.last_suggested(release.discogs_id)
    return Suggestion(
        release=release,
        last_played=_unwatched(release, history) if seen is None else Seen(seen),
        affinity=sum(weights[tag] for tag in shared),
        shared=shared,
        held_back=stale is not None and suggested is not None and suggested > stale,
        fits_hour=max((hour.get(tag, 0.0) for tag in tags), default=0.0),
    )


def _order(suggestion: Suggestion, seed: str) -> tuple[object, ...]:
    """Held-back last, then longest unplayed, most like it, best thought of.

    The day it last played orders them, not the moment. A record played
    forty days ago and one played forty-one are not meaningfully different,
    and ordering by the moment would leave every record in a bucket of its
    own, where being like what just played could never decide anything: the
    collection is bought in batches, so a record's date is shared with a
    handful of others and its timestamp with none of them.

    A record nothing can date at all sorts ahead of every dated one, since
    the whole question is which has waited longest and it has waited for as
    long as anything is known.
    """
    rating = suggestion.release.rating
    return (
        suggestion.held_back,
        *_waited(suggestion.last_played),
        -suggestion.affinity,
        -suggestion.fits_hour,
        -(_UNRATED if rating is None else rating),
        _shuffle(suggestion.release, seed),
    )


def _waited(last_played: LastPlayed) -> tuple[bool, date]:
    """Undated first, then by the day: the moment a play was seen, or the
    moment nothing has been seen since."""
    match last_played:
        case Undated():
            return (False, date.min)
        case Seen(at=at) | Unseen(since=at):
            return (True, at.date())


def _this_hour(
    releases: Sequence[Release], history: History, now: datetime | None
) -> dict[str, float]:
    """How often each tag turns up in what plays around this hour.

    Every listen within a few hours of ``now``, on any day, counted by the
    tags of the record it was: the fraction of them with each tag. So a
    shelf played at random scores every tag alike and separates nothing,
    while a jazz-at-breakfast habit scores Jazz near 1 at breakfast.

    Read in whatever zone ``now`` is in, because the question is about
    someone's evening rather than about UTC.
    """
    if now is None:
        return {}
    tags = {release.discogs_id: _tags(release) for release in releases}
    counted: Counter[str] = Counter()
    plays = 0
    for release_id, at in history.each_play():
        if not _near(at.astimezone(now.tzinfo).hour, now.hour):
            continue
        plays += 1
        counted.update(tags.get(release_id, frozenset()))
    return {tag: count / plays for tag, count in counted.items()} if plays else {}


def _near(hour: int, of: int) -> bool:
    """Whether two hours of the day are within the window, around midnight
    as much as around noon."""
    apart = abs(hour - of)
    return min(apart, 24 - apart) <= _HOUR_WINDOW


def _unwatched(release: Release, history: History) -> Unseen | Undated:
    """Since when a record with no listen has not been seen to play."""
    known = [moment for moment in (history.began_at, release.added_at) if moment]
    return Unseen(max(known)) if known else Undated()


def _tags(release: Release) -> frozenset[str]:
    """How the record is filed, as one vocabulary.

    A genre and a style differ by how finely they cut, and weighting by
    rarity measures that on its own, so keeping them apart would only add a
    second knob answering the same question.
    """
    return frozenset(release.genres) | frozenset(release.styles)


def _weights(releases: Sequence[Release]) -> dict[str, float]:
    """How much each tag says, by how few records have it.

    The usual inverse document frequency, with the +1 so a tag every record
    has scores above nothing rather than exactly nothing: sharing it is
    weak evidence, not the absence of evidence.
    """
    counts = Counter(tag for release in releases for tag in _tags(release))
    total = len(releases)
    return {tag: math.log(1 + total / count) for tag, count in counts.items()}


def _shuffle(release: Release, seed: str) -> str:
    """Where a record falls among the ones nothing else separates."""
    return hashlib.sha256(f"{seed}:{release.discogs_id}".encode()).hexdigest()
