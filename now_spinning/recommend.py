"""Every record is scored and none is excluded. Filtering to the records that
share a style with what just played leaves a record whose styles are its own
with no candidates at all, where a score leaves it with a worse suggestion."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .collection.release import Release
from .history import History

# Hours either side of now that still count as this time of day: wide enough
# that a record played at nine speaks for one suggested at seven, narrow
# enough to say nothing about a Sunday morning.
_HOUR_WINDOW = 3

# Ratings run 1 to 5 and about half the shelf has none. Ranking the unrated
# last would bury half the shelf under every 1-star record.
_UNRATED = 3.5


@dataclass(frozen=True)
class Seen:
    at: datetime


@dataclass(frozen=True)
class Unseen:
    """Not seen playing since ``since``: the later of the history's start and
    the day the record came home, the most recent moment it could still have
    played unwatched."""

    since: datetime


@dataclass(frozen=True)
class Undated: ...


LastPlayed = Seen | Unseen | Undated


@dataclass(frozen=True)
class Suggestion:
    release: Release
    last_played: LastPlayed
    affinity: float
    shared: tuple[str, ...]
    fits_hour: float = 0.0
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
    """``seed`` orders the records nothing else separates. ``repeat_after``
    holds back a record suggested more recently than that."""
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
    # By the day: records are bought in batches, so a date is shared with a
    # handful of others and a timestamp with none, and nothing further down
    # the order could ever decide.
    match last_played:
        case Undated():
            return (False, date.min)
        case Seen(at=at) | Unseen(since=at):
            return (True, at.date())


def _this_hour(
    releases: Sequence[Release], history: History, now: datetime | None
) -> dict[str, float]:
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
    apart = abs(hour - of)
    return min(apart, 24 - apart) <= _HOUR_WINDOW


def _unwatched(release: Release, history: History) -> Unseen | Undated:
    known = [moment for moment in (history.began_at, release.added_at) if moment]
    return Unseen(max(known)) if known else Undated()


def _tags(release: Release) -> frozenset[str]:
    return frozenset(release.genres) | frozenset(release.styles)


def _weights(releases: Sequence[Release]) -> dict[str, float]:
    counts = Counter(tag for release in releases for tag in _tags(release))
    total = len(releases)
    # Inverse document frequency. The +1 keeps a tag every record has above
    # zero: sharing it is weak evidence, not none.
    return {tag: math.log(1 + total / count) for tag, count in counts.items()}


def _shuffle(release: Release, seed: str) -> str:
    return hashlib.sha256(f"{seed}:{release.discogs_id}".encode()).hexdigest()
