from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from ..collection.collection import Collection
from ..collection.matching import Query, Reading, artist_similarity, find
from ..collection.release import Release
from ..collection.titles import normalize
from ..playback import IdentifiedAs
from .files import month_files, path_for
from .lines import Lines, ListenLine, PlaybackLine, merged, read_month
from .listens import Identity, Listen, Playback
from .sides import assigned


@dataclass(frozen=True)
class NamedListen(Listen):
    identity: Identity


@dataclass(frozen=True)
class NamedPlayback(Playback):
    identity: Identity


@dataclass(frozen=True)
class NamedSide:
    """A side whose tracks the collection lacked when they played."""

    playback: NamedPlayback
    listens: tuple[NamedListen, ...]
    """Those now named."""


def sides_to_name(
    directory: Path,
    collection: Collection,
    *,
    min_title_similarity: float,
    now: datetime,
) -> list[NamedSide]:
    """The sides of the last NAMED_WITHIN that the collection can now name. One
    still playing has no playback line yet, so it is left out."""
    since = now - NAMED_WITHIN
    history_lines = _lines_since(directory, since)
    playback_lines = sorted(history_lines.playbacks, key=lambda line: line.started_at)
    last_end = max((line.ends_at for line in playback_lines), default=since)
    # A listen of the side still playing would count as the side before's.
    ended = [line for line in history_lines.listens if line.ends_at <= last_end]
    on_playbacks, _ = assigned(playback_lines, ended)
    named_sides = (
        _named(playback_line, listen_lines, collection, min_title_similarity)
        for playback_line, listen_lines in zip(
            playback_lines, on_playbacks, strict=True
        )
        if playback_line.started_at >= since
    )
    return [named_side for named_side in named_sides if named_side is not None]


NAMED_WITHIN = timedelta(days=30)
"""A record bought later than this after it played is likelier another copy of it."""


def _lines_since(directory: Path, since: datetime) -> Lines:
    first_month = path_for(directory, since).name
    return merged(
        read_month(path) for path in month_files(directory) if path.name >= first_month
    )


def _named(
    playback_line: PlaybackLine,
    listen_lines: Sequence[ListenLine],
    collection: Collection,
    min_title_similarity: float,
) -> NamedSide | None:
    unnamed = [
        (line, line.identified_as)
        for line in listen_lines
        if line.release_id is None and line.identified_as is not None
    ]
    if not unnamed:
        return None
    readings = _on_one_side(
        [identified_as for _, identified_as in unnamed],
        playback_line,
        collection,
        min_title_similarity,
    )
    if readings is None:
        return None
    listens = [
        _as_named(line, identified_as, reading)
        for (line, identified_as), reading in zip(unnamed, readings, strict=True)
    ]
    ended_side = playback_line.ended_side
    if unnamed[-1][0] is listen_lines[-1] and _played_out(listens[-1], readings[-1]):
        ended_side = True
        listens[-1] = replace(listens[-1], ended_side=True)
    return NamedSide(
        playback=NamedPlayback(
            started_at=playback_line.started_at,
            ended_at=playback_line.ends_at,
            identity=listens[-1].identity,
            listens=playback_line.listens,
            ended_side=ended_side,
        ),
        listens=tuple(listens),
    )


def _on_one_side(
    side: Sequence[IdentifiedAs],
    playback_line: PlaybackLine,
    collection: Collection,
    min_title_similarity: float,
) -> list[Reading] | None:
    """A reading for each, all of one side of one release, and the one the playback
    names where it names one. None where that leaves none, or leaves a choice of
    releases."""
    releases: Sequence[Release] = collection.releases
    if playback_line.release_id is not None:
        releases = [
            release
            for release in releases
            if release.discogs_id == playback_line.release_id
        ]
    found: list[dict[int, Reading]] = []
    for identified_as in side:
        readings = _readings(identified_as, releases, min_title_similarity)
        releases = [reading.release for reading in readings.values()]
        if not releases:
            return None
        found.append(readings)
    if len(releases) != 1:
        return None
    readings = [by_release[releases[0].discogs_id] for by_release in found]
    sides = {reading.track.side for reading in readings}
    if playback_line.side is not None:
        sides.add(playback_line.side)
    return readings if len(sides) == 1 else None


def _readings(
    identified_as: IdentifiedAs,
    releases: Sequence[Release],
    min_title_similarity: float,
) -> dict[int, Reading]:
    """By release. Only the title and the credit check an identification this
    late, so the credit must agree."""
    artist = normalize(identified_as.artist)
    query = Query(
        artist=identified_as.artist,
        title=identified_as.title,
        duration_ms=identified_as.duration_ms,
    )
    # The credit is checked before the title too, or another artist's closer
    # title would hide the right one.
    credited = [release for release in releases if _credits(release, artist)]
    return {
        reading.release.discogs_id: reading
        for reading in find(credited, query, min_title_similarity)
        if reading.artist_similarity >= _MIN_CREDIT_AGREEMENT
    }


def _credits(release: Release, artist: str) -> bool:
    credits = {release.credit(track) for track in release.tracks} | {release.artist}
    return any(
        artist_similarity(artist, normalize(credit)) >= _MIN_CREDIT_AGREEMENT
        for credit in credits
        if credit is not None
    )


_MIN_CREDIT_AGREEMENT = 0.8


def _as_named(
    line: ListenLine, identified_as: IdentifiedAs, reading: Reading
) -> NamedListen:
    return NamedListen(
        started_at=line.started_at,
        ended_at=line.ends_at,
        identity=Identity(
            release=reading.release.info(),
            track=reading.track.info(_duration_ms(identified_as, reading)),
            fingerprint=True,
            title_similarity=reading.title_similarity,
        ),
        corrected=True,
        ended_side=line.ended_side,
        identified_as=identified_as,
    )


def _duration_ms(identified_as: IdentifiedAs, reading: Reading) -> int | None:
    track = reading.track
    if reading.medley_part is not None:
        return track.duration_ms
    if track.duration_ms is None or track.duration_learned:
        # A learned duration is another pressing's.
        return identified_as.duration_ms or track.duration_ms
    return track.duration_ms


def _played_out(listen: NamedListen, reading: Reading) -> bool:
    if reading.release.next_on_side(reading.track) is not None:
        return False
    duration_ms = listen.identity.track.duration_ms
    return (
        duration_ms is not None
        and listen.seconds * 1000 >= duration_ms * _NEAR_END_FRACTION
    )


_NEAR_END_FRACTION = 0.8
