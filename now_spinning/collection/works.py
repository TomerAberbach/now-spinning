"""What is filed under each track's title, and the track durations a pressing
filed elsewhere lends a tracklist that lists none, learned from a work source,
kept between processes and laid over the tracklists.

Two threads reach the cache: the learning pass records on a worker while the
identify task overlays the cache on a thread of its own. There is no lock, so
keep every update here to one attribute store.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from .. import journal
from ..files import CacheFile, as_object, moment
from ..journal import entries
from ..progress import Report, unreported
from ..thread import to_thread
from .release import Release, Track
from .source import WorkSearch, WorkSource, WorkSourceUnavailable
from .titles import base_title, normalize, similar_titles
from .work import FiledTrack, Work, WorkFacts, WorkName


def work_cache_path(cache_dir: Path) -> Path:
    return cache_dir / "musicbrainz.json"


class WorkCache:
    def __init__(self, path: Path):
        self._file = CacheFile(path)
        payload = as_object(self._file.read())
        if payload.get("version") != _CACHE_VERSION:
            payload = {}
        self._learned = _parse(payload)
        self._durations = _parse_durations(payload)

    def record(
        self, credit: str, title: str, facts: WorkFacts | None, *, at: datetime
    ) -> None:
        # A new dict stored once, because an overlay may be reading the old one.
        self._learned = {
            **self._learned,
            _key(credit, title): _Learned(facts=facts, at=at.isoformat()),
        }
        self._save()

    def record_durations(
        self,
        release_id: int,
        by_position: dict[str, int] | None,
        *,
        at: datetime,
    ) -> None:
        self._durations = {
            **self._durations,
            str(release_id): _Durations(by_position=by_position, at=at.isoformat()),
        }
        self._save()

    def _save(self) -> None:
        serialized = {
            "version": _CACHE_VERSION,
            "releases": {
                release_id: {
                    "found": durations.by_position is not None,
                    "durations": durations.by_position or {},
                    "at": durations.at,
                }
                for release_id, durations in self._durations.items()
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
        self._file.write(serialized)

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
        """What was learned, laid over what the tracklists lack: a track's
        work where it has none, and a learned duration where it lists
        none. A duration already there, published or observed, stands."""
        overlaid_releases: list[Release] = []
        for release in releases:
            durations = self.durations(release.discogs_id) or {}
            tracks = tuple(
                self._overlaid(release, track, durations) for track in release.tracks
            )
            overlaid_releases.append(
                replace(release, tracks=tracks) if tracks != release.tracks else release
            )
        return overlaid_releases

    def durations(self, release_id: int) -> dict[str, int] | None:
        durations = self._durations.get(str(release_id))
        return None if durations is None else durations.by_position

    def _overlaid(
        self, release: Release, track: Track, durations: dict[str, int]
    ) -> Track:
        if track.work is None and (credit := release.credit(track)) is not None:
            facts = self.facts(credit, track.title)
            if facts is not None:
                track = replace(track, work=facts)
        if track.duration_ms is None and (duration := durations.get(track.position)):
            track = replace(track, duration_ms=duration, duration_learned=True)
        return track

    def facts(self, credit: str, title: str) -> WorkFacts | None:
        learned = self._learned.get(_key(credit, title))
        return None if learned is None else learned.facts

    def unlearned_durations(
        self, releases: Sequence[Release], *, now: datetime, ttl: timedelta
    ) -> list[Release]:
        """The releases listing no duration for some track, whose durations
        nothing was learned about within ``ttl``."""
        pending: list[Release] = []
        for release in releases:
            if all(track.duration_ms is not None for track in release.tracks):
                continue
            learned_at = self.durations_learned_at(release.discogs_id)
            if learned_at is None or now - learned_at > ttl:
                pending.append(release)
        return pending

    def durations_learned_at(self, release_id: int) -> datetime | None:
        durations = self._durations.get(str(release_id))
        return None if durations is None else moment(durations.at)

    def unlearned(
        self, releases: Sequence[Release], *, now: datetime, ttl: timedelta
    ) -> list[tuple[str, str]]:
        """The credits and titles nothing was learned for within ``ttl``,
        each once, in tracklist order. A track credited to no one is skipped,
        because a work is filed under its artist."""
        pending: dict[str, tuple[str, str]] = {}
        for release in releases:
            for track in release.tracks:
                credit = release.credit(track)
                if credit is None:
                    continue
                key = _key(credit, track.title)
                if key in pending:
                    continue
                learned_at = self.learned_at(credit, track.title)
                if learned_at is None or now - learned_at > ttl:
                    pending[key] = (credit, track.title)
        return list(pending.values())

    def learned_at(self, credit: str, title: str) -> datetime | None:
        learned = self._learned.get(_key(credit, title))
        return None if learned is None else moment(learned.at)


@dataclass(frozen=True)
class _Learned:
    facts: WorkFacts | None
    """None where nothing is filed under the title."""
    at: str
    """ISO 8601, when it was learned."""


def _parse(payload: dict[str, Any]) -> dict[str, _Learned]:
    learned: dict[str, _Learned] = {}
    for key, fields in as_object(payload.get("works")).items():
        entry = as_object(fields)
        facts: WorkFacts | None = None
        if entry.get("found"):
            facts = WorkFacts.from_document(entry)
        learned[key] = _Learned(facts=facts, at=str(entry.get("at", "")))
    return learned


_CACHE_VERSION = 1
"""Moved when what is kept changes shape."""


@dataclass(frozen=True)
class _Durations:
    by_position: dict[str, int] | None
    """None where no pressing lent its durations."""
    at: str


def _parse_durations(payload: dict[str, Any]) -> dict[str, _Durations]:
    durations: dict[str, _Durations] = {}
    for release_id, fields in as_object(payload.get("releases")).items():
        entry = as_object(fields)
        by_position: dict[str, int] | None = None
        if entry.get("found"):
            by_position = {
                position: ms
                for position, ms in as_object(entry.get("durations")).items()
                if isinstance(ms, int)
            }
        durations[release_id] = _Durations(
            by_position=by_position, at=str(entry.get("at", ""))
        )
    return durations


def _key(credit: str, title: str) -> str:
    return f"{normalize(credit)}\x1f{normalize(title)}"


@dataclass(frozen=True)
class Learned:
    """What a pass did: how many titles it learned, and what stopped it before
    the rest."""

    count: int = 0
    error: str | None = None
    """Why the source stopped the pass, where it did."""

    @property
    def stopped(self) -> bool:
        return self.error is not None


class Lookups:
    """A pass's lookups of the source, each asked once and answered from the
    pass's own memory after that. A title comes up again as an other name
    two works share, and a credit on every track of a record."""

    def __init__(self, source: WorkSource):
        self._source = source
        self._searches: dict[str, WorkSearch] = {}
        self._names: dict[str, tuple[str, ...]] = {}

    async def works_named(self, title: str) -> WorkSearch:
        search = self._searches.get(title)
        if search is None:
            search = await self._source.works_named(title)
            self._searches[title] = search
        return search

    async def names_of(self, credit: str) -> tuple[str, ...]:
        """Every name a credit's artists are filed under. A credit of several
        artists is looked up a part at a time, since the source files each
        on their own, and a part takes the first artist found whose own
        names agree with it, so a namesake ranked above them is passed over.
        A credit the source does not file is its own names."""
        names = self._names.get(credit)
        if names is None:
            parts = credit_parts(credit)
            found: list[str] = list(parts)
            for part in parts:
                artists = await self._source.artists_named(part)
                found.extend(
                    next((names for names in artists if names_agree(part, names)), ())
                )
            names = tuple(dict.fromkeys(found))
            self._names[credit] = names
        return names


class WorkLearning:
    """The pass that fills the cache from the source. A pass records each
    answer as it comes, so one that stops leaves the rest to the next."""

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
        self._again_since: datetime | None = None
        """When learning again was asked for, until a pass reaches the end."""

    @property
    def cache(self) -> WorkCache:
        return self._cache

    async def learn(
        self,
        releases: Sequence[Release],
        *,
        again: bool = False,
        report: Report = unreported,
    ) -> Learned:
        """``again`` learns the titles learned within the TTL too, each keeping
        what it has until its answer comes. A pass the source stopped goes on
        from there at the next. ``report`` is told how many titles and
        tracklists of how many are asked about.

        Never raises. A title or release that fails on its own is skipped
        this pass and journaled, so one odd title never stops the rest. The
        source refusing past what can be waited out, or being unreachable,
        ends the pass, since every title after it would fail the same way."""
        now = self._wall_clock()
        if again and self._again_since is None:
            self._again_since = now
        ttl = (
            self._ttl
            if self._again_since is None
            else min(self._ttl, now - self._again_since)
        )
        pending = self._cache.unlearned(releases, now=now, ttl=ttl)
        pending_durations = self._cache.unlearned_durations(releases, now=now, ttl=ttl)
        if not pending and not pending_durations:
            self._again_since = None
            return Learned()
        learned = 0
        error: str | None = None
        total = len(pending) + len(pending_durations)
        try:
            lookups = Lookups(self._source)
            for done, (credit, title) in enumerate(pending, start=1):
                if await self._learn_title(credit, title, lookups):
                    learned += 1
                report(done, total)
            for done, release in enumerate(pending_durations, start=len(pending) + 1):
                if await self._learn_durations(release):
                    learned += 1
                report(done, total)
        except Exception as raised:
            journal.write(entries.WorkPassFailed.of(raised))
            error = type(raised).__name__
        else:
            self._again_since = None
        if learned:
            journal.write(entries.WorkPass(tracks=learned))
        return Learned(count=learned, error=error)

    async def _learn_title(self, credit: str, title: str, lookups: Lookups) -> bool:
        try:
            facts = await facts_of(title, credit, lookups)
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

    async def _learn_durations(self, release: Release) -> bool:
        try:
            lent = await durations_of(release, self._source)
        except WorkSourceUnavailable:
            raise
        except Exception as error:
            journal.write(
                entries.DurationLearnFailed.of(error, release_id=release.discogs_id)
            )
            return False
        if isinstance(lent, str):
            await to_thread(
                self._cache.record_durations,
                release.discogs_id,
                None,
                at=self._wall_clock(),
            )
            journal.write(
                entries.DurationUnlearned(release_id=release.discogs_id, reason=lent)
            )
            return True
        await to_thread(
            self._cache.record_durations,
            release.discogs_id,
            lent.by_position,
            at=self._wall_clock(),
        )
        journal.write(
            entries.DurationLearned(
                release_id=release.discogs_id,
                tracks=len(lent.by_position),
                formats=lent.formats,
            )
        )
        return True

    async def aclose(self) -> None:
        await self._source.aclose()


async def facts_of(title: str, credit: str, lookups: Lookups) -> WorkFacts | None:
    """What the works found under ``title`` say about a track credited to
    ``credit``. None where none is filed under the title itself: a search
    matches loosely, so a work is counted only where one of its names is the
    title. Each other name of the artist's works is then searched for in
    turn, because a name is shared with whatever else is filed under it, and
    answers for itself. The credit's own other names are asked for once, and
    every filed composer is compared against them, so a title shared by a
    hundred works costs the one search."""
    search = await lookups.works_named(title)
    filed = [work for work in search.works if _filed_under(work, title)]
    if not filed:
        return None
    credit_names = await lookups.names_of(credit)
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
                name=name, unambiguous=await _unambiguous(name, credit_names, lookups)
            )
        )
    return WorkFacts(unambiguous=_alone(search, filed, theirs), names=tuple(names))


_MAX_NAMES_SEARCHED = 8
"""Each other name is one more search, and a classical work is filed under a name per
language and catalogue spelling, so a title keeps this many. A name searched again in
a pass is answered from the pass's own memory."""


async def _unambiguous(
    name: str, credit_names: tuple[str, ...], lookups: Lookups
) -> bool:
    search = await lookups.works_named(name)
    filed = [work for work in search.works if _filed_under(work, name)]
    theirs = [work for work in filed if _credited_to(work, credit_names)]
    return _alone(search, filed, theirs)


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


def _alone(search: WorkSearch, filed: list[Work], theirs: list[Work]) -> bool:
    """The title is unambiguous only where the search was complete, because
    a title with more works like it than a page holds is a common one."""
    return search.complete and bool(theirs) and len(theirs) == len(filed)


@dataclass(frozen=True)
class LentDurations:
    """The durations one pressing filed elsewhere lends, by our positions, and
    the pressing's formats."""

    by_position: dict[str, int]
    formats: tuple[str, ...]


Unlent = Literal["no_release", "tracklist_differs"]
"""Why no pressing lends its durations."""


async def durations_of(release: Release, source: WorkSource) -> LentDurations | Unlent:
    """The track durations of a pressing of ``release`` filed elsewhere, or the
    reason none lends them. A pressing lends its durations only where it lists
    as many tracks as ours and every title agrees in order, vinyl first
    because a vinyl edit runs shorter than a CD's. The search is by the
    title's base and the first credit, because a subtitle and a second
    credit are spelled differently on every service."""
    filed_releases = await source.releases_titled(
        base_title(release.title),
        None if release.artist is None else credit_parts(release.artist)[0],
    )
    candidates = [
        filed_release
        for filed_release in filed_releases
        if filed_release.track_count == len(release.tracks)
    ]
    if not candidates:
        return "no_release"
    candidates.sort(key=lambda filed_release: not filed_release.on_vinyl)
    for filed_release in candidates[:_MAX_PRESSINGS_ASKED]:
        filed = await source.release_tracks(filed_release.release_id)
        if _same_tracklist(release, filed):
            last_of_sides = {
                track.position
                for track in release.tracks
                if release.next_on_side(track) is None
            }
            return LentDurations(
                by_position={
                    track.position: filed_track.duration_ms
                    for track, filed_track in zip(release.tracks, filed, strict=True)
                    if filed_track.duration_ms is not None
                    and track.position not in last_of_sides
                },
                formats=filed_release.formats,
            )
    return "tracklist_differs"


def credit_parts(credit: str) -> tuple[str, ...]:
    """The artists a credit names, as Discogs joins them."""
    return tuple(part for part in (p.strip() for p in credit.split(",")) if part) or (
        credit,
    )


_MAX_PRESSINGS_ASKED = 3
"""Pressings filed under one title are asked for vinyl first until one lists the same
tracks, and no more than this, so a title filed under many editions does not spend a
pass on its own."""


def _same_tracklist(release: Release, filed: tuple[FiledTrack, ...]) -> bool:
    if len(filed) != len(release.tracks):
        return False
    return all(
        similar_titles(track.title, filed_track.title) >= _SAME_TITLE
        for track, filed_track in zip(release.tracks, filed, strict=True)
    )


_SAME_TITLE = 0.8
"""The match ratio a tracklist's titles are held to, pair by pair."""
