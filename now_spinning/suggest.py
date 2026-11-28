"""Every record is scored and none is excluded. Filtering to the records that
share a style with what just played leaves a record whose styles are its own
with no releases at all, where a score leaves it with a worse suggestion."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from .collection.release import Release
from .history import CurrentPlay, History


@dataclass(frozen=True)
class UnplayedInWindow:
    """No play in the window since ``since``."""

    since: datetime
    """The later of the history's start and the day the record came home, the latest
    moment a play of it could have gone unrecorded."""


@dataclass(frozen=True)
class Undated: ...


@dataclass(frozen=True)
class PlayedInWindow:
    at: datetime


LastPlayed = PlayedInWindow | UnplayedInWindow | Undated


@dataclass(frozen=True)
class Suggestion:
    release: Release
    last_played: LastPlayed
    affinity: float
    shared: tuple[str, ...]
    fits_hour: float
    held_back: bool


def rank(
    releases: Sequence[Release],
    history: History,
    *,
    just_played_release: Release | None,
    at: datetime,
    repeat_after: timedelta,
    seed: str | None = None,
    zone: tzinfo | None = None,
    current_play: CurrentPlay | None = None,
) -> list[Suggestion]:
    """``at`` is the moment asked about. ``repeat_after`` holds back a record
    suggested more recently than that, other than within ``current_play``, so
    the sides of one play are answered alike. ``seed`` orders the records nothing
    else separates, and defaults to the listener's date, so an evening of
    sides is answered the same way and the next day afresh. ``zone`` is the
    listener's, which hours and days are read in. None reads each moment by
    the machine's rules for that moment, so a play either side of a
    daylight-saving change keeps its own offset."""
    if seed is None:
        seed = at.astimezone(zone).date().isoformat()
    weights = _weights(releases)
    hour_shares = _this_hour(releases, history, at, zone)
    just_played_tags: frozenset[str] = (
        _tags(just_played_release) if just_played_release is not None else frozenset()
    )
    stale_at = at - repeat_after
    suggested_at = history.suggested_at(outside=current_play)
    suggestions = [
        _suggestion(
            release,
            history,
            just_played_tags,
            weights,
            stale_at,
            hour_shares,
            zone,
            suggested_at.get(release.discogs_id),
        )
        for release in releases
        if just_played_release is None or not release.same_master(just_played_release)
    ]
    return sorted(suggestions, key=lambda suggestion: _order(suggestion, seed))


def _weights(releases: Sequence[Release]) -> dict[str, float]:
    counts = Counter(tag for release in releases for tag in _tags(release))
    total = len(releases)
    # Inverse document frequency. The +1 keeps a tag every record has above
    # zero: sharing it is weak evidence, not none.
    return {tag: math.log(1 + total / count) for tag, count in counts.items()}


def _this_hour(
    releases: Sequence[Release], history: History, at: datetime, zone: tzinfo | None
) -> dict[str, float]:
    hour = at.astimezone(zone).hour
    tags_by_release_id = {release.discogs_id: _tags(release) for release in releases}
    counted: Counter[str] = Counter()
    plays = 0
    for release_id, played_at in history.each_play():
        if not _near(played_at.astimezone(zone).hour, hour):
            continue
        plays += 1
        counted.update(tags_by_release_id.get(release_id, frozenset()))
    return {tag: count / plays for tag, count in counted.items()} if plays else {}


def _near(play_hour: int, hour: int) -> bool:
    apart = abs(play_hour - hour)
    return min(apart, 24 - apart) <= _HOUR_WINDOW


_HOUR_WINDOW = 3
"""Hours either side of now that still count as this time of day: wide enough that a
record played at nine speaks for one suggested at seven, narrow enough to say nothing
about a Sunday morning."""


def _suggestion(
    release: Release,
    history: History,
    just_played_tags: frozenset[str],
    weights: dict[str, float],
    stale_at: datetime,
    hour_shares: Mapping[str, float],
    zone: tzinfo | None,
    suggested_at: datetime | None,
) -> Suggestion:
    tags = _tags(release)
    shared = tuple(sorted(tags & just_played_tags))
    return Suggestion(
        release=release,
        last_played=_last_played(release, history, zone),
        affinity=sum(weights[tag] for tag in shared),
        shared=shared,
        held_back=suggested_at is not None and suggested_at > stale_at,
        fits_hour=max((hour_shares.get(tag, 0.0) for tag in tags), default=0.0),
    )


def _tags(release: Release) -> frozenset[str]:
    return frozenset(release.tags)


def _last_played(release: Release, history: History, zone: tzinfo | None) -> LastPlayed:
    played_at = history.last_played(release.discogs_id)
    if played_at is None:
        return _unplayed_in_window(release, history, zone)
    return PlayedInWindow(played_at.astimezone(zone))


def _unplayed_in_window(
    release: Release, history: History, zone: tzinfo | None
) -> UnplayedInWindow | Undated:
    known_ats = [at for at in (history.began_at, release.added_at) if at]
    return UnplayedInWindow(max(known_ats).astimezone(zone)) if known_ats else Undated()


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


def by_hour(suggestions: Sequence[Suggestion]) -> list[Suggestion]:
    """The suggestions with those that fit the hour best first, in the order
    given where they fit alike. One held back stays behind the rest."""
    return sorted(suggestions, key=lambda one: (one.held_back, -one.fits_hour))


def _waited(last_played: LastPlayed) -> tuple[bool, date]:
    # By the day: records are bought in batches, so a date is shared with a
    # handful of others and a timestamp with none, and nothing further down
    # the order could ever decide.
    match last_played:
        case Undated():
            return (False, date.min)
        case PlayedInWindow(at=at) | UnplayedInWindow(since=at):
            return (True, at.date())


_UNRATED = 3.5
"""Ratings run 1 to 5 and about half the collection has none. Ranking the unrated last
would bury half the collection under every 1-star record."""


def _shuffle(release: Release, seed: str) -> str:
    return hashlib.sha256(f"{seed}:{release.discogs_id}".encode()).hexdigest()
