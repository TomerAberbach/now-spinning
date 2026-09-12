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
    releases_by_id: dict[int, Release] = {}
    played: set[int] = set()
    for line in lines:
        match line.entry:
            case CollectionRelease() as collection_release:
                releases_by_id[collection_release.discogs_id] = release_of(
                    collection_release
                )
            case IdentifyAccepted(release_id=release_id):
                played.add(release_id)
            case _:
                pass
    if not releases_by_id:
        raise ValueError(
            "no collection.release entry; nothing was identified in this "
            "session, so there is no example to make"
        )
    if len(played) > 1:
        raise ValueError(
            f"{len(played)} records played; an example is one record, so split "
            "the journal first"
        )
    return (
        releases_by_id[next(iter(played))]
        if played
        else next(iter(releases_by_id.values()))
    )


@dataclass(frozen=True)
class Answer:
    clip_start_t: float
    clip_end_t: float
    t: float
    identification: Identification | None
    position: str | None = None


def answers(lines: list[Line]) -> list[Answer]:
    """Relies on a response being written straight after its own request and
    an acceptance straight after the response it acted on. An answer holds
    the identification the acceptance took, which need not be the first the
    identifier ranked."""
    answers: list[Answer] = []
    identify_request: IdentifyRequest | None = None
    identifications: tuple[Identification, ...] = ()
    for line in lines:
        match line.entry:
            case IdentifyRequest() as entry:
                identify_request = entry
            case IdentifyResponse(raw=raw) if identify_request is not None:
                identifications = parse_response(raw)
                answers.append(
                    Answer(
                        clip_start_t=identify_request.clip_start_t,
                        clip_end_t=identify_request.clip_end_t,
                        t=line.t,
                        identification=(
                            identifications[0] if identifications else None
                        ),
                    )
                )
                identify_request = None
            case IdentifyAccepted() as accepted if answers:
                answers[-1] = replace(
                    answers[-1],
                    position=accepted.position,
                    identification=_accepted_identification(
                        identifications, accepted, answers[-1].identification
                    ),
                )
            case _:
                pass
    return answers


def _accepted_identification(
    identifications: tuple[Identification, ...],
    accepted: IdentifyAccepted,
    ranked_first: Identification | None,
) -> Identification | None:
    """The acceptance records the offset it seeded from, which is the one
    measurement that picks an identification out of the response. A journal
    written before it was recorded is read as accepting the first."""
    if accepted.play_offset_ms is None:
        return ranked_first
    return next(
        (
            identification
            for identification in identifications
            if identification.play_offset_ms == accepted.play_offset_ms
            and identification.sample_end_ms == accepted.sample_end_ms
        ),
        ranked_first,
    )


def fingerprinted_start(answer: Answer) -> float | None:
    identification = answer.identification
    if identification is None or identification.play_offset_ms is None:
        return None
    sampled = answer.clip_start_t + (identification.sample_end_ms or 0) / 1000
    return sampled - identification.play_offset_ms / 1000


def _track_named(release: Release, title: str) -> str | None:
    scored = [
        (similar_titles(title, track.title), track.position) for track in release.tracks
    ]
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
        if start is None or answer.identification is None:
            continue
        title = answer.identification.title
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
            or line.entry.to_state != "playing"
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
    track_starts: list[TrackStart] = []
    spare_onsets = list(onsets)
    spare_unnamed = list(unnamed)
    previous_t: float | None = None
    expected_t: float | None = onsets[0] if onsets else None

    for track in release.tracks:
        start = named.get(track.position)
        anchor = Anchor.FINGERPRINT
        if start is None and expected_t is not None:
            target = expected_t
            reachable = [
                t for t in spare_onsets if previous_t is None or t > previous_t
            ]
            nearest = min(reachable, key=lambda t: abs(t - target), default=None)
            if nearest is not None and abs(nearest - target) <= _ONSET_TOLERANCE_S:
                start, anchor = nearest, Anchor.BOUNDARY
                spare_onsets.remove(nearest)
        if start is None and previous_t is not None:
            unnamed_start = next(
                ((t, title) for t, title in spare_unnamed if t > previous_t), None
            )
            if unnamed_start is not None:
                start, anchor = unnamed_start[0], Anchor.MISMATCH
                spare_unnamed.remove(unnamed_start)
        if start is None:
            if expected_t is None:
                continue
            start, anchor = round(expected_t, 1), Anchor.EXTRAPOLATED

        track_starts.append(TrackStart(start, track.position, anchor))
        previous_t = start
        expected_t = (
            None if track.duration_ms is None else start + track.duration_ms / 1000
        )
    return sorted(track_starts, key=by_t)


def keep_reviewed_starts(
    previous_example: Example | None, track_starts: list[TrackStart]
) -> list[TrackStart]:
    if previous_example is None:
        return track_starts
    reviewed_track_starts = {
        track_start.position: track_start
        for track_start in previous_example.track_starts
        if track_start.anchor.reviewed
    }
    kept_track_starts: dict[str, TrackStart] = {}
    for track_start in track_starts:
        earlier_track_start = reviewed_track_starts.get(track_start.position)
        kept_track_starts[track_start.position] = (
            earlier_track_start
            # A mismatch is timed by a fingerprint but its identity is an
            # assumption, so only a fingerprint overwrites a reviewed start.
            if earlier_track_start is not None
            and track_start.anchor is not Anchor.FINGERPRINT
            else track_start
        )
    for position, track_start in reviewed_track_starts.items():
        kept_track_starts.setdefault(position, track_start)
    return sorted(kept_track_starts.values(), key=by_t)


def identifications(
    answers: list[Answer], release: Release, track_starts: list[TrackStart]
) -> list[tuple[float, TruthIdentification]]:
    tracks_by_position = {track.position: track for track in release.tracks}
    truth_identifications: list[tuple[float, TruthIdentification]] = []
    for answer in answers:
        playing_track_start = playing_at(track_starts, answer.clip_end_t)
        if playing_track_start is None:
            continue
        position = playing_track_start.position
        track = tracks_by_position[position]
        identification = answer.identification
        if identification is None:
            truth_identifications.append(
                (answer.clip_end_t, TruthIdentification(position, matched=False))
            )
            continue
        truth_identifications.append(
            (
                answer.clip_end_t,
                TruthIdentification(
                    position=position,
                    title=(
                        identification.title
                        if identification.title != track.title
                        else None
                    ),
                    album=(
                        identification.album
                        if identification.album != release.title
                        else None
                    ),
                    duration_ms=(
                        identification.duration_ms
                        if identification.duration_ms != track.duration_ms
                        else None
                    ),
                    confidence=identification.confidence,
                ),
            )
        )
    return truth_identifications


@dataclass(frozen=True)
class Export:
    example: Example
    unplaced: tuple[str, ...]


def derive(
    journal_contents: JournalContents, previous_example: Example | None = None
) -> Export:
    paired_answers = answers(journal_contents.lines)
    named, unnamed = measured_starts(paired_answers, journal_contents.release)
    track_starts = keep_reviewed_starts(
        previous_example,
        place_tracks(
            journal_contents.release,
            named,
            unnamed,
            music_onsets(
                journal_contents.lines,
                journal_contents.block_ms,
                journal_contents.levels,
            ),
        ),
    )
    placed = {track_start.position for track_start in track_starts}
    example = Example(
        release=journal_contents.release,
        block_ms=journal_contents.block_ms,
        levels=journal_contents.levels,
        track_starts=track_starts,
        identifications=identifications(
            paired_answers, journal_contents.release, track_starts
        ),
        noise_floor_dbfs=noise_floor(journal_contents.lines),
    )
    unplaced = tuple(
        track.position
        for track in journal_contents.release.tracks
        if track.position not in placed
    )
    return Export(example, unplaced)
