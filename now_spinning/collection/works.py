"""What is filed under each track's title, and the track durations a pressing
filed elsewhere lends a tracklist that lists none, learned from a work source,
kept between processes and laid over the tracklists.

Two threads reach the cache: the learning pass records on a worker while the
identify task overlays the cache on a thread of its own. There is no lock, so
keep every update here to one attribute store.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import journal
from ..files import as_array, as_object, moment, read_json, write_json
from ..journal import entries
from ..thread import to_thread
from .release import Release, Track
from .source import WorkLookup, WorkSearch, WorkSource, WorkSourceUnavailable
from .titles import normalize, similar_titles
from .work import FiledTrack, Work, WorkFacts, WorkName

# Moved when what is kept changes shape.
_CACHE_VERSION = 1


# Each other name is one more search, and a classical work is filed under a
# name per language and catalogue spelling, so a title keeps this many. A
# name searched again in a pass is answered from the pass's own memory.
_MAX_NAMES_SEARCHED = 8

# Pressings of one album are fetched vinyl first until one lists the same
# tracks, and no more than this, so an album filed under many editions does
# not spend a pass on its own.
_MAX_PRESSINGS_FETCHED = 3


@dataclass(frozen=True)
class _Learned:
    """``facts`` is None where nothing is filed under the title."""

    facts: WorkFacts | None
    at: str
    """ISO 8601, when it was learned."""


@dataclass(frozen=True)
class _Lengths:
    """``by_position`` is None where no pressing lent its lengths."""

    by_position: dict[str, int] | None
    formats: tuple[str, ...]
    at: str


def credit_of(release: Release, track: Track) -> str:
    """Who the track is credited to: its own credit where Discogs lists one,
    and the release's otherwise."""
    return ", ".join(track.artists) if track.artists else release.artist


def _key(credit: str, title: str) -> str:
    return f"{normalize(credit)}\x1f{normalize(title)}"


def _parse_lengths(payload: dict[str, Any]) -> dict[str, _Lengths]:
    lengths: dict[str, _Lengths] = {}
    for release_id, fields in as_object(payload.get("releases")).items():
        entry = as_object(fields)
        by_position: dict[str, int] | None = None
        if entry.get("found"):
            by_position = {
                position: ms
                for position, ms in as_object(entry.get("lengths")).items()
                if isinstance(ms, int)
            }
        lengths[release_id] = _Lengths(
            by_position=by_position,
            formats=tuple(str(fmt) for fmt in as_array(entry.get("formats"))),
            at=str(entry.get("at", "")),
        )
    return lengths


def _parse(raw: object) -> dict[str, _Learned]:
    payload = as_object(raw)
    if payload.get("version") != _CACHE_VERSION:
        return {}
    learned: dict[str, _Learned] = {}
    for key, fields in as_object(payload.get("works")).items():
        entry = as_object(fields)
        facts: WorkFacts | None = None
        if entry.get("found"):
            facts = WorkFacts.from_document(entry)
        learned[key] = _Learned(facts=facts, at=str(entry.get("at", "")))
    return learned


class WorkCache:
    def __init__(self, path: Path):
        self._path = path
        self._unwritable = False
        raw = read_json(path)
        self._learned = _parse(raw)
        payload = as_object(raw)
        self._lengths = (
            _parse_lengths(payload) if payload.get("version") == _CACHE_VERSION else {}
        )

    def facts(self, credit: str, title: str) -> WorkFacts | None:
        learned = self._learned.get(_key(credit, title))
        return None if learned is None else learned.facts

    def learned_at(self, credit: str, title: str) -> datetime | None:
        learned = self._learned.get(_key(credit, title))
        return None if learned is None else moment(learned.at)

    def record(
        self, credit: str, title: str, facts: WorkFacts | None, *, at: datetime
    ) -> None:
        # A new dict stored once, because an overlay may be reading the old one.
        self._learned = {
            **self._learned,
            _key(credit, title): _Learned(facts=facts, at=at.isoformat()),
        }
        self._save()

    def lengths(self, release_id: int) -> dict[str, int] | None:
        lengths = self._lengths.get(str(release_id))
        return None if lengths is None else lengths.by_position

    def lengths_learned_at(self, release_id: int) -> datetime | None:
        lengths = self._lengths.get(str(release_id))
        return None if lengths is None else moment(lengths.at)

    def record_lengths(
        self,
        release_id: int,
        by_position: dict[str, int] | None,
        *,
        formats: tuple[str, ...] = (),
        at: datetime,
    ) -> None:
        self._lengths = {
            **self._lengths,
            str(release_id): _Lengths(
                by_position=by_position, formats=formats, at=at.isoformat()
            ),
        }
        self._save()

    def _save(self) -> None:
        serialized = {
            "version": _CACHE_VERSION,
            "releases": {
                release_id: {
                    "found": lengths.by_position is not None,
                    "lengths": lengths.by_position or {},
                    "formats": list(lengths.formats),
                    "at": lengths.at,
                }
                for release_id, lengths in self._lengths.items()
            },
            "works": {
                key: {
                    "found": learned.facts is not None,
                    **(learned.facts or WorkFacts()).as_document(),
                    "at": learned.at,
                }
                for key, learned in self._learned.items()
            },
        }
        try:
            write_json(self._path, serialized)
        except OSError as error:
            if not self._unwritable:
                journal.write(
                    entries.WorkCacheUnwritable.of(error, path=str(self._path))
                )
            self._unwritable = True
            return
        if self._unwritable:
            journal.write(entries.WorkCacheWritable(path=str(self._path)))
            self._unwritable = False

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
        """What was learned, laid over what the tracklists lack: a track's
        work where it has none, and a learned duration where it lists
        none. A duration already there, published or observed, stands."""
        overlaid_releases: list[Release] = []
        for release in releases:
            lengths = self.lengths(release.discogs_id) or {}
            tracks = tuple(
                self._overlaid(release, track, lengths) for track in release.tracks
            )
            overlaid_releases.append(
                replace(release, tracks=tracks) if tracks != release.tracks else release
            )
        return overlaid_releases

    def _overlaid(
        self, release: Release, track: Track, lengths: dict[str, int]
    ) -> Track:
        if track.work is None:
            facts = self.facts(credit_of(release, track), track.title)
            if facts is not None:
                track = replace(track, work=facts)
        if track.duration_ms is None and (length := lengths.get(track.position)):
            track = replace(track, duration_ms=length, duration_learned=True)
        return track

    def unlearned_lengths(
        self, releases: Sequence[Release], *, now: datetime, ttl: timedelta
    ) -> list[Release]:
        """The releases listing no duration for some track, whose lengths
        nothing was learned about within ``ttl``."""
        pending: list[Release] = []
        for release in releases:
            if all(track.duration_ms is not None for track in release.tracks):
                continue
            learned_at = self.lengths_learned_at(release.discogs_id)
            if learned_at is None or now - learned_at > ttl:
                pending.append(release)
        return pending

    def unlearned(
        self, releases: Sequence[Release], *, now: datetime, ttl: timedelta
    ) -> list[tuple[str, str]]:
        """The credits and titles nothing was learned for within ``ttl``,
        each once, in tracklist order."""
        pending: dict[str, tuple[str, str]] = {}
        for release in releases:
            for track in release.tracks:
                credit = credit_of(release, track)
                key = _key(credit, track.title)
                if key in pending:
                    continue
                learned_at = self.learned_at(credit, track.title)
                if learned_at is None or now - learned_at > ttl:
                    pending[key] = (credit, track.title)
        return list(pending.values())


async def facts_of(
    title: str, credit: str, lookup: WorkLookup, credits: CreditNames
) -> WorkFacts | None:
    """What the works found under ``title`` say about a track credited to
    ``credit``. None where none is filed under the title itself: a search
    matches loosely, so a work is counted only where one of its names is the
    title. Each other name of the artist's works is then searched for in
    turn, because a name is shared with whatever else is filed under it, and
    answers for itself. The credit's own other names are asked for once, and
    every filed composer is compared against them, so a title shared by a
    hundred works costs the one search."""
    search = await lookup.works_named(title)
    filed = [work for work in search.works if _filed_under(work, title)]
    if not filed:
        return None
    credit_names = await credits.names_of(credit)
    theirs = [work for work in filed if _credited_to(work, credit_names)]
    other_names = tuple(
        dict.fromkeys(
            name
            for work in theirs
            for name in work.names
            if normalize(name) != normalize(title)
        )
    )
    names: list[WorkName] = []
    for name in other_names[:_MAX_NAMES_SEARCHED]:
        names.append(
            WorkName(
                name=name, unambiguous=await _unambiguous(name, credit_names, lookup)
            )
        )
    return WorkFacts(unambiguous=_alone(search, filed, theirs), names=tuple(names))


async def _unambiguous(
    name: str, credit_names: tuple[str, ...], lookup: WorkLookup
) -> bool:
    search = await lookup.works_named(name)
    filed = [work for work in search.works if _filed_under(work, name)]
    theirs = [work for work in filed if _credited_to(work, credit_names)]
    return _alone(search, filed, theirs)


def _alone(search: WorkSearch, filed: list[Work], theirs: list[Work]) -> bool:
    """The title is unambiguous only where the search was complete, because
    a title with more works like it than a page holds is a common one."""
    return search.complete and bool(theirs) and len(theirs) == len(filed)


def _filed_under(work: Work, title: str) -> bool:
    return any(normalize(name) == normalize(title) for name in work.names)


def _credited_to(work: Work, credit_names: tuple[str, ...]) -> bool:
    return any(
        names_agree(work_credit.name, credit_names) for work_credit in work.credits
    )


def names_agree(name: str, names: tuple[str, ...]) -> bool:
    """Whether ``name`` is one of ``names``, whole, once normalized.
    Containment would let a surname filed as an alias stand for every
    namesake."""
    name_q = normalize(name)
    return any(name_q == normalize(other) for other in names)


def credit_parts(credit: str) -> tuple[str, ...]:
    """The artists a credit names, as Discogs joins them."""
    return tuple(part for part in (p.strip() for p in credit.split(",")) if part) or (
        credit,
    )


class CreditNames:
    """Every name a credit's artists are filed under, asked for once per
    credit in a pass, because the tracks of a collection share their
    credits. A credit of several artists is looked up a part at a time,
    since the source files each on their own, and a part takes the first
    artist found whose own names agree with it, so a namesake ranked above
    them is passed over. A credit the source does not file is its own
    names."""

    def __init__(self, lookup: WorkLookup):
        self._lookup = lookup
        self._names: dict[str, tuple[str, ...]] = {}

    async def names_of(self, credit: str) -> tuple[str, ...]:
        names = self._names.get(credit)
        if names is None:
            parts = credit_parts(credit)
            found: list[str] = list(parts)
            for part in parts:
                artists = await self._lookup.artists_named(part)
                found.extend(
                    next((names for names in artists if names_agree(part, names)), ())
                )
            names = tuple(dict.fromkeys(found))
            self._names[credit] = names
        return names


@dataclass(frozen=True)
class Learned:
    """What a pass did: how many titles it learned, and whether the source
    stopped it before the rest."""

    count: int = 0
    stopped: bool = False


@dataclass(frozen=True)
class LentLengths:
    """The lengths one pressing filed elsewhere lends, by our positions, and
    the pressing's formats."""

    by_position: dict[str, int]
    formats: tuple[str, ...]


async def lengths_of(release: Release, lookup: WorkLookup) -> LentLengths | str:
    """The track lengths of a pressing of ``release`` filed elsewhere, or the
    reason none lends them. A pressing lends its lengths only where it lists
    as many tracks as ours and every title agrees in order, vinyl first
    because a vinyl edit runs shorter than a CD's. The search is by the
    title's base and the first credit, because a subtitle and a second
    credit are spelled differently on every service."""
    listings = await lookup.releases_titled(
        _base_title(release.title), credit_parts(release.artist)[0]
    )
    candidates = [
        listing for listing in listings if listing.track_count == len(release.tracks)
    ]
    if not candidates:
        return "no_release"
    candidates.sort(key=lambda listing: not listing.on_vinyl)
    for listing in candidates[:_MAX_PRESSINGS_FETCHED]:
        filed = await lookup.release_tracks(listing.release_id)
        if _same_tracklist(release, filed):
            last_of_sides = {
                release.tracks_on_side(side)[-1].position for side in release.sides
            }
            return LentLengths(
                by_position={
                    track.position: filed_track.length_ms
                    for track, filed_track in zip(release.tracks, filed, strict=True)
                    if filed_track.length_ms is not None
                    and track.position not in last_of_sides
                },
                formats=listing.formats,
            )
    return "tracklist_differs"


_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\([^)]*\)\s*$")


def _base_title(title: str) -> str:
    return _TRAILING_PARENTHETICAL_RE.sub("", title).strip() or title


def _same_tracklist(release: Release, filed: tuple[FiledTrack, ...]) -> bool:
    if len(filed) != len(release.tracks):
        return False
    return all(
        similar_titles(track.title, filed_track.title) >= _SAME_TITLE
        for track, filed_track in zip(release.tracks, filed, strict=True)
    )


# The match ratio a tracklist's titles are held to, pair by pair.
_SAME_TITLE = 0.8


class WorkLearning:
    """The pass that fills the cache from the source, and the overlay the
    cache lays over the tracklists. A pass records each answer as it comes,
    so one that stops leaves the rest to the next."""

    def __init__(
        self,
        cache: WorkCache,
        source: WorkSource,
        *,
        ttl: timedelta,
        wall_clock: Callable[[], datetime],
    ):
        self._cache = cache
        self._source = source
        self._ttl = ttl
        self._wall_clock = wall_clock

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
        return self._cache.overlay(releases)

    async def learn(self, releases: Sequence[Release]) -> Learned:
        """Never raises. A title or release that fails on its own is skipped
        this pass and journaled, so one odd title never stops the rest. The
        source refusing past what can be waited out ends the pass, since
        every title after it would be refused too."""
        now = self._wall_clock()
        pending = self._cache.unlearned(releases, now=now, ttl=self._ttl)
        pending_lengths = self._cache.unlearned_lengths(
            releases, now=now, ttl=self._ttl
        )
        if not pending and not pending_lengths:
            return Learned()
        learned = 0
        stopped = False
        try:
            async with self._source.opened() as lookup:
                credits = CreditNames(lookup)
                for credit, title in pending:
                    if await self._learn_title(credit, title, lookup, credits):
                        learned += 1
                for release in pending_lengths:
                    if await self._learn_lengths(release, lookup):
                        learned += 1
        except Exception as error:
            journal.write(entries.WorksLearnFailed.of(error))
            stopped = True
        if learned:
            journal.write(entries.WorksLearned(tracks=learned))
        return Learned(count=learned, stopped=stopped)

    async def _learn_title(
        self, credit: str, title: str, lookup: WorkLookup, credits: CreditNames
    ) -> bool:
        try:
            facts = await facts_of(title, credit, lookup, credits)
        except WorkSourceUnavailable:
            raise
        except Exception as error:
            journal.write(entries.WorkLearnFailed.of(error, credit=credit, title=title))
            return False
        await to_thread(self._cache.record, credit, title, facts, at=self._wall_clock())
        journal.write(
            entries.WorkLearned(
                credit=credit,
                title=title,
                found=facts is not None,
                unambiguous=facts is not None and facts.unambiguous,
                names=tuple(name.name for name in facts.names)
                if facts is not None
                else (),
            )
        )
        return True

    async def _learn_lengths(self, release: Release, lookup: WorkLookup) -> bool:
        try:
            lent = await lengths_of(release, lookup)
        except WorkSourceUnavailable:
            raise
        except Exception as error:
            journal.write(
                entries.DurationsLearnFailed.of(error, release_id=release.discogs_id)
            )
            return False
        if isinstance(lent, str):
            await to_thread(
                self._cache.record_lengths,
                release.discogs_id,
                None,
                at=self._wall_clock(),
            )
            journal.write(
                entries.DurationsUnlearned(release_id=release.discogs_id, reason=lent)
            )
            return True
        await to_thread(
            self._cache.record_lengths,
            release.discogs_id,
            lent.by_position,
            formats=lent.formats,
            at=self._wall_clock(),
        )
        journal.write(
            entries.DurationsLearned(
                release_id=release.discogs_id,
                tracks=len(lent.by_position),
                formats=lent.formats,
            )
        )
        return True
