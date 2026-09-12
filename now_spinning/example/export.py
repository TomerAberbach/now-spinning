from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ..collection.release import Release, release_of
from ..collection.titles import similar_titles
from ..config import Config
from ..identify.acrcloud import parse_response
from ..identify.identification import Identification
from ..journal import entries
from ..journal.entries import (
    CollectionRelease,
    IdentifyAccepted,
    IdentifyRequest,
    IdentifyResponse,
    Levels,
    TurntableTransitioned,
)
from ..journal.reader import Line, Span, parsed, trace
from . import Anchor, Example, TrackStart, TruthIdentification, by_t, playing_at

# Two fingerprints of one track further apart than this are the side being
# played twice in one session.
_SAME_PLAY_TOLERANCE_S = 60.0

# A music onset further than this from where the durations expect a track is
# a quiet passage inside one rather than the start of one.
_ONSET_TOLERANCE_S = 30.0

_GROOVE_NOISE_MAX_DBFS = Config().turntable.max_groove_noise_dbfs

_SAME_TITLE = Config().discogs.min_match_ratio

_TIME_KEYS = entries.time_base_keys()


def rebase(raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    origin = min(
        (
            Span.ending_at(raw["t"], raw["block_ms"], raw["dbfs"]).start_t
            for raw in raws
            if raw.get("kind") == Levels.kind
        ),
        default=0.0,
    )
    if origin <= 0:
        return raws
    return [
        {
            key: (round(value - origin, 3) if key in _TIME_KEYS else value)
            for key, value in raw.items()
        }
        for raw in raws
    ]


@dataclass(frozen=True)
class JournalContents:
    lines: list[Line]
    header: list[dict[str, Any]]
    release: Release
    block_ms: int
    levels: list[float]


def read_journal(raws: list[dict[str, Any]]) -> JournalContents:
    raws = rebase(raws)
    lines = list(parsed(raws))
    header = [raw for raw in raws if raw.get("kind") == entries.ProcessStarted.kind]
    release = played_release(lines)
    block_ms, levels = trace(
        Span.ending_at(line.t, line.entry.block_ms, line.entry.dbfs)
        for line in lines
        if isinstance(line.entry, Levels)
    )
    if not levels:
        raise ValueError(
            "no level trace; the session ran with [journal] levels = false"
        )
    return JournalContents(lines, header, release, block_ms, levels)


def played_release(lines: list[Line]) -> Release:
    releases: dict[int, Release] = {}
    played: set[int] = set()
    for line in lines:
        match line.entry:
            case CollectionRelease() as entry:
                releases[entry.discogs_id] = release_of(entry)
            case IdentifyAccepted(release_id=release_id):
                played.add(release_id)
            case _:
                pass
    if not releases:
        raise ValueError(
            "no collection.release entry; nothing was identified in this "
            "session, so there is no example to make"
        )
    if len(played) > 1:
        raise ValueError(
            f"{len(played)} records played; an example is one record, so split "
            "the journal first"
        )
    return releases[next(iter(played))] if played else next(iter(releases.values()))


@dataclass(frozen=True)
class Answer:
    clip_start_t: float
    clip_end_t: float
    t: float
    recording: Identification | None
    position: str | None = None


def answers(lines: list[Line]) -> list[Answer]:
    """Relies on a response being written straight after its own request and
    an acceptance straight after the response it acted on."""
    paired: list[Answer] = []
    request: IdentifyRequest | None = None
    for line in lines:
        match line.entry:
            case IdentifyRequest() as entry:
                request = entry
            case IdentifyResponse(raw=raw) if request is not None:
                candidates = parse_response(raw)
                paired.append(
                    Answer(
                        clip_start_t=request.clip_start_t,
                        clip_end_t=request.clip_end_t,
                        t=line.t,
                        recording=candidates[0] if candidates else None,
                    )
                )
                request = None
            case IdentifyAccepted(position=position) if paired:
                paired[-1] = replace(paired[-1], position=position)
            case _:
                pass
    return paired


def fingerprinted_start(answer: Answer) -> float | None:
    recording = answer.recording
    if recording is None or recording.play_offset_ms is None:
        return None
    sampled = answer.clip_start_t + (recording.sample_end_ms or 0) / 1000
    return sampled - recording.play_offset_ms / 1000


def _track_named(release: Release, title: str) -> str | None:
    scored = [(similar_titles(title, t.title), t.position) for t in release.tracks]
    best = max(scored, default=None)
    if best is None or best[0] < _SAME_TITLE:
        return None
    return best[1]


def measured_starts(
    answers: list[Answer], release: Release
) -> tuple[dict[str, float], list[tuple[float, str]]]:
    clusters: dict[tuple[str, str], list[float]] = {}
    for answer in answers:
        start = fingerprinted_start(answer)
        if start is None or answer.recording is None:
            continue
        title = answer.recording.title
        position = answer.position or _track_named(release, title)
        clusters.setdefault((position or "", title), []).append(start)

    named: dict[str, float] = {}
    unnamed: list[tuple[float, str]] = []
    for (position, title), times in clusters.items():
        times.sort()
        first = [t for t in times if t - times[0] <= _SAME_PLAY_TOLERANCE_S]
        measured = round(first[len(first) // 2], 1)
        if position:
            named[position] = measured
        else:
            unnamed.append((measured, title))
    return named, sorted(unnamed)


def music_onsets(lines: list[Line], block_ms: int, levels: list[float]) -> list[float]:
    block_s = block_ms / 1000.0
    onsets: list[float] = []
    for line in lines:
        if (
            not isinstance(line.entry, TurntableTransitioned)
            or line.entry.next != "playing"
        ):
            continue
        index = min(round(line.t / block_s), len(levels) - 1)
        while index > 0 and levels[index] > _GROOVE_NOISE_MAX_DBFS:
            index -= 1
        onsets.append(round((index + 1) * block_s, 1))
    return sorted(onsets)


def noise_floor(lines: list[Line]) -> float | None:
    for line in lines:
        if (
            isinstance(line.entry, TurntableTransitioned)
            and line.entry.floor is not None
        ):
            return round(line.entry.floor, 1)
    return None


def place_tracks(
    release: Release,
    named: dict[str, float],
    unnamed: list[tuple[float, str]],
    onsets: list[float],
) -> list[TrackStart]:
    starts: list[TrackStart] = []
    spare_onsets = list(onsets)
    spare_unnamed = list(unnamed)
    previous: float | None = None
    expected: float | None = onsets[0] if onsets else None

    for track in release.tracks:
        start = named.get(track.position)
        anchor = Anchor.FINGERPRINT
        if start is None and expected is not None:
            target = expected
            reachable = [t for t in spare_onsets if previous is None or t > previous]
            nearest = min(reachable, key=lambda t: abs(t - target), default=None)
            if nearest is not None and abs(nearest - target) <= _ONSET_TOLERANCE_S:
                start, anchor = nearest, Anchor.BOUNDARY
                spare_onsets.remove(nearest)
        if start is None and previous is not None:
            candidate = next(
                ((t, title) for t, title in spare_unnamed if t > previous), None
            )
            if candidate is not None:
                start, anchor = candidate[0], Anchor.MISMATCH
                spare_unnamed.remove(candidate)
        if start is None:
            if expected is None:
                continue
            start, anchor = round(expected, 1), Anchor.EXTRAPOLATED

        starts.append(TrackStart(start, track.position, anchor))
        previous = start
        expected = (
            None if track.duration_ms is None else start + track.duration_ms / 1000
        )
    return sorted(starts, key=by_t)


def keep_reviewed_starts(
    previous: Example | None, starts: list[TrackStart]
) -> list[TrackStart]:
    if previous is None:
        return starts
    reviewed = {
        start.position: start
        for start in previous.track_starts
        if start.anchor.reviewed
    }
    kept: dict[str, TrackStart] = {}
    for start in starts:
        earlier = reviewed.get(start.position)
        kept[start.position] = (
            earlier if earlier is not None and not start.anchor.fingerprinted else start
        )
    for position, start in reviewed.items():
        kept.setdefault(position, start)
    return sorted(kept.values(), key=by_t)


def identifications(
    answers: list[Answer], release: Release, starts: list[TrackStart]
) -> list[tuple[float, TruthIdentification]]:
    by_position = {t.position: t for t in release.tracks}
    reports: list[tuple[float, TruthIdentification]] = []
    for answer in answers:
        playing = playing_at(starts, answer.clip_end_t)
        if playing is None:
            continue
        position = playing.position
        track = by_position[position]
        recording = answer.recording
        if recording is None:
            reports.append(
                (answer.clip_end_t, TruthIdentification(position, matched=False))
            )
            continue
        reports.append(
            (
                answer.clip_end_t,
                TruthIdentification(
                    position=position,
                    title=recording.title if recording.title != track.title else None,
                    album=recording.album if recording.album != release.title else None,
                    duration_ms=(
                        recording.duration_ms
                        if recording.duration_ms != track.duration_ms
                        else None
                    ),
                    confidence=recording.confidence,
                ),
            )
        )
    return reports


@dataclass(frozen=True)
class Export:
    example: Example
    unplaced: tuple[str, ...]


def derive(session: JournalContents, previous: Example | None = None) -> Export:
    heard = answers(session.lines)
    named, unnamed = measured_starts(heard, session.release)
    starts = keep_reviewed_starts(
        previous,
        place_tracks(
            session.release,
            named,
            unnamed,
            music_onsets(session.lines, session.block_ms, session.levels),
        ),
    )
    placed = {start.position for start in starts}
    example = Example(
        release=session.release,
        block_ms=session.block_ms,
        levels=session.levels,
        track_starts=starts,
        identifications=identifications(heard, session.release, starts),
        noise_floor_dbfs=noise_floor(session.lines),
    )
    unplaced = tuple(
        track.position
        for track in session.release.tracks
        if track.position not in placed
    )
    return Export(example, unplaced)
