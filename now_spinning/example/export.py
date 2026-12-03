from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

from ..collection.release import Release, Track, releases_in
from ..collection.titles import similar_titles
from ..config import Config
from ..identify import identifications_in
from ..identify.identification import Identification
from ..journal import entries
from ..journal.entries import (
    IdentifyAccepted,
    IdentifyRequest,
    IdentifyReturned,
    Levels,
    TurntableTransitioned,
)
from ..journal.reader import LevelRun, Line, parsed, trace
from . import (
    Example,
    StartSource,
    TrackStart,
    TruthIdentification,
    by_t,
    playing_at,
    truth_track,
)


@dataclass(frozen=True)
class JournalContents:
    lines: list[Line]
    header: list[dict[str, Any]]
    release: Release
    block_ms: int
    levels: list[float]


def read_journal(raws: list[dict[str, Any]]) -> JournalContents:
    raws = rebase(without_trailing_idle(without_leading_idle(raws)))
    lines = list(parsed(raws))
    header = [
        without_home(raw)
        for raw in raws
        if raw.get("kind") == entries.ProcessStarted.kind
    ]
    release = played_release(lines)
    block_ms, levels = trace(
        LevelRun.ending_at(line.t, line.entry.block_ms, line.entry.dbfs)
        for line in lines
        if isinstance(line.entry, Levels)
    )
    if not levels:
        raise ValueError(
            "no level trace; the process ran with [journal] levels = false"
        )
    return JournalContents(lines, header, release, block_ms, levels)


def without_home(process_started: dict[str, Any]) -> dict[str, Any]:
    """An example is committed, and home is where the user lives."""
    config = {
        key: value for key, value in process_started["config"].items() if key != "home"
    }
    return {**process_started, "config": config}


def without_leading_idle(raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drops the levels well before the first transition."""
    first_transition_t = next(
        (raw["t"] for raw in raws if raw.get("kind") == TurntableTransitioned.kind),
        None,
    )
    if first_transition_t is None:
        return raws
    return [
        raw
        for raw in raws
        if raw.get("kind") != Levels.kind
        or raw["t"] >= first_transition_t - _KEPT_IDLE_S
    ]


def without_trailing_idle(raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drops the levels well after the last transition, where it was to idle and
    nothing audible followed."""
    transitions = [raw for raw in raws if raw.get("kind") == TurntableTransitioned.kind]
    if not transitions or transitions[-1]["to_state"] != "idle":
        return raws
    # Idle refuses music after a timeout, so it can follow the last transition.
    cutoff_t = max(transitions[-1]["t"], _last_audible_t(raws)) + _KEPT_IDLE_S
    return [
        raw
        for raw in raws
        if raw.get("kind") != Levels.kind or _run_start_t(raw) <= cutoff_t
    ]


def _last_audible_t(raws: list[dict[str, Any]]) -> float:
    return max(
        (
            raw["t"]
            for raw in raws
            if raw.get("kind") == Levels.kind
            and max(raw["dbfs"], default=-math.inf) > _GROOVE_NOISE_MAX_DBFS
        ),
        default=-math.inf,
    )


_KEPT_IDLE_S = 45.0
"""Before the first transition, long enough to hold the needle's landing and the
turntable's idle before it."""


def rebase(raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    origin = min(
        (_run_start_t(raw) for raw in raws if raw.get("kind") == Levels.kind),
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


def _run_start_t(raw: dict[str, Any]) -> float:
    return LevelRun.ending_at(raw["t"], raw["block_ms"], raw["dbfs"]).start_t


_GROOVE_NOISE_MAX_DBFS = Config().turntable.max_groove_noise_dbfs

_SAME_TITLE = Config().discogs.min_title_similarity

_TIME_KEYS = entries.time_base_keys()


def played_release(lines: list[Line]) -> Release:
    """An acceptance records the likeliest of its readings, which can move
    between pressings of one record as the playhead narrows them, so the
    pressing is the latest acceptance's."""
    releases_by_id = releases_in(lines)
    played = [
        line.entry.release_id
        for line in lines
        if isinstance(line.entry, IdentifyAccepted)
    ]
    if not releases_by_id:
        raise ValueError(
            "no collection.release entry; nothing was identified in this "
            "session, so there is no example to make"
        )
    records = {
        (release.artist, release.title)
        if (release := releases_by_id.get(release_id))
        else release_id
        for release_id in played
    }
    if len(records) > 1:
        raise ValueError(
            f"{len(records)} records played; an example is one record, so split "
            "the journal first"
        )
    return releases_by_id[played[-1]] if played else next(iter(releases_by_id.values()))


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
    placed = {track_start.position for track_start in track_starts}
    unplaced = tuple(
        track.position
        for track in journal_contents.release.tracks
        if track.position not in placed
    )
    return Export(example, unplaced)


@dataclass(frozen=True)
class RecordedOutcome:
    clip_start_t: float
    clip_end_t: float
    identification: Identification | None
    position: str | None = None


def answers(lines: list[Line]) -> list[RecordedOutcome]:
    """Relies on an outcome being written straight after its own request. An
    answer holds the identification the acceptance took, which need not be the
    first the identifier ranked, and may be accepted long after its outcome
    when it was held until the collection grew."""
    answered: list[tuple[RecordedOutcome, tuple[Identification, ...]]] = []
    latest: int | None = None
    identify_request: IdentifyRequest | None = None
    for line in lines:
        match line.entry:
            case IdentifyRequest() as entry:
                identify_request = entry
            case IdentifyReturned(raw=raw):
                latest = None
                if identify_request is None:
                    continue
                stretch = identify_request.stretch or 1.0
                identifications = tuple(
                    identification.as_played(stretch)
                    for identification in identifications_in(raw)
                )
                answer = RecordedOutcome(
                    clip_start_t=identify_request.clip_start_t,
                    clip_end_t=identify_request.clip_end_t,
                    identification=identifications[0] if identifications else None,
                )
                answered.append((answer, identifications))
                latest = len(answered) - 1
                identify_request = None
            case IdentifyAccepted() as accepted:
                _apply_acceptance(answered, accepted, latest)
            case _:
                pass
    return [answer for answer, _ in answered]


def _apply_acceptance(
    answered: list[tuple[RecordedOutcome, tuple[Identification, ...]]],
    accepted: IdentifyAccepted,
    latest: int | None,
) -> None:
    found = _seeded_from(answered, accepted, latest)
    if found is None:
        return
    index, identification = found
    answer, identifications = answered[index]
    answered[index] = (
        replace(answer, position=accepted.position, identification=identification),
        identifications,
    )


def _seeded_from(
    answered: list[tuple[RecordedOutcome, tuple[Identification, ...]]],
    accepted: IdentifyAccepted,
    latest: int | None,
) -> tuple[int, Identification | None] | None:
    """The answer and identification the acceptance seeded from, picked out by
    the offset it recorded. A journal written before the offset was recorded
    is read as accepting the first ranked in the latest outcome, which has no
    answer when its request is missing from the journal."""
    if accepted.play_offset_ms is None:
        return None if latest is None else (latest, answered[latest][0].identification)
    for index in reversed(range(len(answered))):
        for identification in answered[index][1]:
            if (
                identification.play_offset_ms == accepted.play_offset_ms
                and identification.clip_end_ms == accepted.clip_end_ms
            ):
                return index, identification
    return None


def measured_starts(
    answers: list[RecordedOutcome], release: Release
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


def fingerprinted_start(answer: RecordedOutcome) -> float | None:
    identification = answer.identification
    if identification is None or identification.play_offset_ms is None:
        return None
    measured_at = identification.measured_at(
        answer.clip_end_t, answer.clip_end_t - answer.clip_start_t
    )
    return measured_at - identification.play_offset_ms / 1000


def _track_named(release: Release, title: str) -> str | None:
    scored = [
        (similar_titles(title, track.title), track.position) for track in release.tracks
    ]
    best = max(scored, default=None)
    if best is None or best[0] < _SAME_TITLE:
        return None
    return best[1]


_SAME_PLAY_TOLERANCE_S = 60.0
"""Two fingerprints of one track further apart than this are the side being played twice
in one session."""


def keep_reviewed_starts(
    previous_example: Example | None, track_starts: list[TrackStart]
) -> list[TrackStart]:
    if previous_example is None:
        return track_starts
    reviewed_track_starts = {
        track_start.position: track_start
        for track_start in previous_example.track_starts
        if track_start.source.reviewed
    }
    kept_track_starts: dict[str, TrackStart] = {}
    for track_start in track_starts:
        earlier_track_start = reviewed_track_starts.get(track_start.position)
        kept_track_starts[track_start.position] = (
            earlier_track_start
            # An unlisted start is timed by a fingerprint but its identity is an
            # assumption, so only a fingerprint overwrites a reviewed start.
            if earlier_track_start is not None
            and track_start.source is not StartSource.FINGERPRINT
            else track_start
        )
    for position, track_start in reviewed_track_starts.items():
        kept_track_starts.setdefault(position, track_start)
    return sorted(kept_track_starts.values(), key=by_t)


def place_tracks(
    release: Release,
    named: dict[str, float],
    unnamed: list[tuple[float, str]],
    onsets: list[float],
) -> list[TrackStart]:
    placement = _Placement(
        named,
        spare_onsets=list(onsets),
        spare_unnamed=list(unnamed),
        expected_t=onsets[0] if onsets else None,
    )
    track_starts: list[TrackStart] = []
    for side_index, side in enumerate(_sides_in_played_order(release, named)):
        for track_index, track in enumerate(release.tracks_on_side(side)):
            placed = placement.start_of(
                track, opens_side=side_index > 0 and track_index == 0
            )
            if placed is None:
                continue
            start, source = placed
            track_starts.append(TrackStart(start, track.position, source))
            placement.advance_past(track, start)
    return sorted(track_starts, key=by_t)


def _sides_in_played_order(release: Release, named: dict[str, float]) -> list[str]:
    """In the order their fingerprints put them, and any side with none after
    the rest in tracklist order."""

    def first_named(side: str) -> float:
        return min(
            (
                named[track.position]
                for track in release.tracks_on_side(side)
                if track.position in named
            ),
            default=math.inf,
        )

    return sorted(release.sides, key=first_named)


@dataclass
class _Placement:
    named: dict[str, float]
    spare_onsets: list[float]
    spare_unnamed: list[tuple[float, str]]
    expected_t: float | None
    """Where the durations put the next track's start."""
    previous_t: float | None = None

    def start_of(
        self, track: Track, *, opens_side: bool
    ) -> tuple[float, StartSource] | None:
        start = self.named.get(track.position)
        if start is not None:
            return start, StartSource.FINGERPRINT
        onset = self._onset(opens_side=opens_side)
        if onset is not None:
            self.spare_onsets.remove(onset)
            return onset, StartSource.BOUNDARY
        unnamed_start = self._unnamed_start()
        if unnamed_start is not None:
            self.spare_unnamed.remove(unnamed_start)
            return unnamed_start[0], StartSource.UNLISTED
        if self.expected_t is None:
            return None
        return round(self.expected_t, 1), StartSource.EXTRAPOLATED

    def advance_past(self, track: Track, start: float) -> None:
        self.previous_t = start
        self.expected_t = (
            None if track.duration_ms is None else start + track.duration_ms / 1000
        )

    def _onset(self, *, opens_side: bool) -> float | None:
        later_onsets = [
            t
            for t in self.spare_onsets
            if self.previous_t is None or t > self.previous_t
        ]
        if opens_side:
            return _side_onset(later_onsets, self.expected_t)
        return _nearest_onset(later_onsets, self.expected_t)

    def _unnamed_start(self) -> tuple[float, str] | None:
        if self.previous_t is None:
            return None
        previous_t = self.previous_t
        return next(
            ((t, title) for t, title in self.spare_unnamed if t > previous_t), None
        )


def _side_onset(later_onsets: list[float], expected_t: float | None) -> float | None:
    """A side goes on after however long the flip took."""
    return next(
        (
            t
            for t in later_onsets
            if expected_t is None or t >= expected_t - _ONSET_TOLERANCE_S
        ),
        None,
    )


def _nearest_onset(later_onsets: list[float], expected_t: float | None) -> float | None:
    if expected_t is None:
        return None
    nearest = min(later_onsets, key=lambda t: abs(t - expected_t), default=None)
    if nearest is None or abs(nearest - expected_t) > _ONSET_TOLERANCE_S:
        return None
    return nearest


_ONSET_TOLERANCE_S = 30.0
"""A music onset further than this from where the durations expect a track is a quiet
passage inside one rather than the start of one."""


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
        while index >= 0 and levels[index] > _GROOVE_NOISE_MAX_DBFS:
            index -= 1
        onsets.append(round((index + 1) * block_s, 1))
    return sorted(onsets)


def identifications(
    answers: list[RecordedOutcome], release: Release, track_starts: list[TrackStart]
) -> list[tuple[float, TruthIdentification]]:
    truth_identifications: list[tuple[float, TruthIdentification]] = []
    for answer in answers:
        playing_track_start = playing_at(track_starts, answer.clip_end_t)
        if playing_track_start is None:
            continue
        position = playing_track_start.position
        track = truth_track(release, position)
        identification = answer.identification
        if identification is None:
            truth_identifications.append(
                (answer.clip_end_t, TruthIdentification(position, recognized=False))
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
                    release_title=(
                        identification.release_title
                        if identification.release_title != release.title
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


def noise_floor(lines: list[Line]) -> float | None:
    for line in lines:
        if (
            isinstance(line.entry, TurntableTransitioned)
            and line.entry.floor is not None
        ):
            return round(line.entry.floor, 1)
    return None
