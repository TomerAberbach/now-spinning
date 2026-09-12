"""What a session journal says was playing, derived for an example.

Everything the session measured is used, and nothing is invented where a
measurement exists. A track's start comes from a fingerprint where the
identifier named it (exact, to a tenth of a second), from the moment music
rose out of the gap before it where it never did (as sharp as the level
trace), and only from running tracklist durations out where the session
recorded neither. Every answer is carried over too, with its confidence, the
album it named and a title that isn't the tracklist's, so a replay is
answered as the session was answered rather than by an invented confident
match.

This is what every committed example asserts, so it is here rather than in
the script that prints it, where a test can reach it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ..collection.release import Release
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
    StateTransition,
)
from ..journal.reader import Line, Span, parsed, trace
from .example import Example, TruthIdentification, playing_at, release_of

# Two identifications of the same track this far apart are the record being
# played twice in one session, not two measurements of one playing.
_SAME_PLAY_TOLERANCE_S = 60.0

# How far a measured music onset may sit from where the durations expect a
# track to begin and still be taken for that track's start. Beyond it the
# onset is a quiet passage inside a track rather than the start of one.
_ONSET_TOLERANCE_S = 30.0

# Where the level trace is walked back to when locating a music onset: the
# groove noise of a gap sits below this, every playing passage above it. The
# session's own threshold, so an example is cut where the pipeline that
# replays it draws the line.
_GROOVE_NOISE_MAX_DBFS = Config().turntable.max_groove_noise_dbfs

# How alike an identification's title and a tracklist title must be for the
# title to name the track: the bar a session matches at.
_SAME_TITLE = Config().discogs.min_match_ratio

_TIME_KEYS = entries.time_base_keys()

# Starts a human is answerable for: a re-export's guess must never overwrite
# one, however the guess was arrived at.
_REVIEWED = ("manual", "legacy")

# What a fingerprint measured itself, rather than what the tracklist order or
# the durations worked out around it.
_FINGERPRINTED = ("fingerprint", "mismatch")


def rebase(raws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shift the time base so the level trace starts at zero.

    ``t`` counts from the moment the process started, and a process writes a
    succession of journals (see docs/journal.md), so a file opened hours in
    starts hours in. Everything below reads ``t`` as an offset into the
    trace, which needs the file's own origin.
    """
    origin = min(
        (
            raw["t"] - len(raw["dbfs"]) * raw["block_ms"] / 1000.0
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
class Session:
    """A journal read for export: what the session played, and its trace."""

    lines: list[Line]
    # The ``session.started`` lines, carried into the example verbatim.
    header: list[dict[str, Any]]
    # The record on the platter.
    release: Release
    block_ms: int
    levels: list[float]


def read_session(raws: list[dict[str, Any]]) -> Session:
    """Read a journal's lines for export.

    Raises ``ValueError`` where no example can be made: nothing was
    identified, more than one record played, or the levels were not traced.
    """
    raws = rebase(raws)
    lines = list(parsed(raws))
    header = [raw for raw in raws if raw.get("kind") == entries.SessionStarted.kind]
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
    return Session(lines, header, release, block_ms, levels)


def played_release(lines: list[Line]) -> Release:
    """Which record played, from what the session accepted rather than from
    how many tracklists it journaled.

    A song pressed on two records that are both on the shelf leaves the
    playhead holding a reading of each, and both tracklists are written down,
    because a replay needs them to narrow the same way. Only one of them is
    the record on the platter.
    """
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
    """One identify answer, paired with the request that drew it."""

    clip_start_t: float
    clip_end_t: float
    t: float
    # The candidate the identifier ranked first, or None for no match.
    recording: Identification | None
    # The track the session accepted the answer as, where it did.
    position: str | None = None


def answers(lines: list[Line]) -> list[Answer]:
    """Every identify answer, paired with the request that drew it.

    A response is written straight after its own request, and an acceptance
    straight after the response it acted on, so the three read off in order.
    """
    paired: list[Answer] = []
    request: IdentifyRequest | None = None
    for line in lines:
        match line.entry:
            case IdentifyRequest() as entry:
                request = entry
            case IdentifyResponse(raw=raw) if request is not None:
                candidates = parse_response(raw or {})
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
    """When the matched recording began, in journal time.

    ``play_offset_ms`` is the position the recording had reached by
    ``sample_end_ms`` into the clip, and neither by the end of the clip nor
    by the time the response came back. Reading it as either stretches every
    start by the seconds the identifier spent thinking, and disagrees with
    itself across a track's own retries. Read this way the retries agree to
    a tenth of a second.
    """
    recording = answer.recording
    if recording is None or recording.play_offset_ms is None:
        return None
    sampled = answer.clip_start_t + (recording.sample_end_ms or 0) / 1000
    return sampled - recording.play_offset_ms / 1000


def _track_named(release: Release, title: str) -> str | None:
    """The position of the track ``title`` names, where one does."""
    scored = [(similar_titles(title, t.title), t.position) for t in release.tracks]
    best = max(scored, default=None)
    if best is None or best[0] < _SAME_TITLE:
        return None
    return best[1]


def measured_starts(
    answers: list[Answer], release: Release
) -> tuple[dict[str, float], list[tuple[float, str]]]:
    """Group the fingerprints into one measurement per recording.

    Retries measure the same start over again, so a cluster collapses to its
    median. A cluster given a title the tracklist lacks is kept, because a
    hidden or untitled track is exactly the one nothing else can place, but
    it can't name its own track, so it comes back separately for the
    tracklist order to attribute.
    """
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
        # Keep the first cluster; a second one is a replay of the same side,
        # which an example doesn't try to represent.
        first = [t for t in times if t - times[0] <= _SAME_PLAY_TOLERANCE_S]
        measured = round(first[len(first) // 2], 1)
        if position:
            named[position] = measured
        else:
            unnamed.append((measured, title))
    return named, sorted(unnamed)


def music_onsets(lines: list[Line], block_ms: int, levels: list[float]) -> list[float]:
    """When music rose out of each gap, from the level trace itself.

    The state machine's own resume is a debounce late and moves with the
    thresholds in force at the time. Walking the trace back from it to the
    last groove-quiet block puts the onset where the music is, and it lands
    within a tenth of a second of a fingerprint that measures the same track
    independently.
    """
    block_s = block_ms / 1000.0
    onsets: list[float] = []
    for line in lines:
        if not isinstance(line.entry, StateTransition) or line.entry.next != "playing":
            continue
        index = min(round(line.t / block_s), len(levels) - 1)
        while index > 0 and levels[index] > _GROOVE_NOISE_MAX_DBFS:
            index -= 1
        onsets.append(round((index + 1) * block_s, 1))
    return sorted(onsets)


def noise_floor(lines: list[Line]) -> float | None:
    """What the noise floor had reached by the time the journal opened.

    A journal opens on a needle drop, so its level trace holds none of the
    idle the floor was learned over, and a replay left to learn one from the
    trace holds the unlearned default through the first side. Every
    transition records the floor in force, and the first of them is the
    earliest reading there is.
    """
    for line in lines:
        if isinstance(line.entry, StateTransition) and line.entry.floor is not None:
            return round(line.entry.floor, 1)
    return None


def place_tracks(
    release: Release,
    named: dict[str, float],
    unnamed: list[tuple[float, str]],
    onsets: list[float],
) -> tuple[list[tuple[float, str]], dict[str, str]]:
    """Give every track a start, preferring the sharpest evidence there is.

    A fingerprint names its own track and times it exactly. Failing that, the
    tracklist says which track comes next and the session says when music
    came back: the onset nearest where the durations expect the track, which
    keeps a quiet passage mid-track from being read as the next track's
    start. Failing that, a fingerprint that named a title the tracklist
    lacks, which times the track exactly but takes its identity from the
    tracklist order. Only a track with none of these is extrapolated.
    """
    starts: list[tuple[float, str]] = []
    anchors: dict[str, str] = {}
    spare_onsets = list(onsets)
    spare_unnamed = list(unnamed)
    previous: float | None = None
    # Nothing precedes the first track, so the first onset is where the
    # durations expect it: the needle came down and music started.
    expected: float | None = onsets[0] if onsets else None

    for track in release.tracks:
        start = named.get(track.position)
        anchor = "fingerprint"
        if start is None and expected is not None:
            target = expected
            reachable = [t for t in spare_onsets if previous is None or t > previous]
            nearest = min(reachable, key=lambda t: abs(t - target), default=None)
            if nearest is not None and abs(nearest - target) <= _ONSET_TOLERANCE_S:
                start, anchor = nearest, "boundary"
                spare_onsets.remove(nearest)
        if start is None and previous is not None:
            candidate = next(
                ((t, title) for t, title in spare_unnamed if t > previous), None
            )
            if candidate is not None:
                start, anchor = candidate[0], "mismatch"
                spare_unnamed.remove(candidate)
        if start is None:
            if expected is None:
                continue
            start, anchor = round(expected, 1), "extrapolated"

        starts.append((start, track.position))
        anchors[track.position] = anchor
        previous = start
        expected = (
            None if track.duration_ms is None else start + track.duration_ms / 1000
        )
    return sorted(starts), anchors


def keep_reviewed_starts(
    previous: Example | None,
    starts: list[tuple[float, str]],
    anchors: dict[str, str],
) -> tuple[list[tuple[float, str]], dict[str, str]]:
    """Carry the committed example's reviewed starts through a re-export.

    A fingerprint may overwrite anything: a measurement of where a recording
    had got to is better evidence than any guess and better than a stale
    correction. Nothing else may overwrite what someone has already looked
    at, which is what makes re-exporting an existing example safe.
    """
    if previous is None:
        return starts, anchors
    reviewed = {
        position: t
        for t, position in previous.track_starts
        if previous.anchors.get(position) in _REVIEWED
    }
    kept: dict[str, tuple[float, str]] = {}
    for t, position in starts:
        if position in reviewed and anchors[position] not in _FINGERPRINTED:
            kept[position] = (reviewed[position], previous.anchors[position])
        else:
            kept[position] = (t, anchors[position])
    # A track this export couldn't place at all keeps whatever it had.
    for position, t in reviewed.items():
        kept.setdefault(position, (t, previous.anchors[position]))
    return (
        sorted((t, position) for position, (t, _) in kept.items()),
        {position: anchor for position, (_, anchor) in kept.items()},
    )


def identifications(
    answers: list[Answer], release: Release, starts: list[tuple[float, str]]
) -> list[tuple[float, TruthIdentification]]:
    """What the identifier said, in order, against what was playing.

    Each answer is filed under the track the finished truth says was playing
    when the clip was taken, which is the only way to file the ones named
    something else or matched nothing at all. A field equal to the
    tracklist's is left out: a report that differs in nothing but confidence
    says only that.
    """
    by_position = {t.position: t for t in release.tracks}
    reports: list[tuple[float, TruthIdentification]] = []
    for answer in answers:
        playing = playing_at(starts, answer.clip_end_t)
        if playing is None:
            continue
        _, position = playing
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
    """An example derived from a session, and what could not be derived."""

    example: Example
    # Tracks on the release nothing could place: nothing identified them, no
    # gap was seen before them and there was no duration to run out from.
    unplaced: tuple[str, ...]


def derive(session: Session, previous: Example | None = None) -> Export:
    """The example a session's journal supports.

    ``previous`` is the example already committed under the same name, whose
    reviewed starts a re-export keeps.
    """
    heard = answers(session.lines)
    named, unnamed = measured_starts(heard, session.release)
    starts, anchors = place_tracks(
        session.release,
        named,
        unnamed,
        music_onsets(session.lines, session.block_ms, session.levels),
    )
    starts, anchors = keep_reviewed_starts(previous, starts, anchors)
    placed = {position for _, position in starts}
    example = Example(
        release=session.release,
        block_ms=session.block_ms,
        levels=session.levels,
        track_starts=starts,
        anchors=anchors,
        identifications=identifications(heard, session.release, starts),
        noise_floor_dbfs=noise_floor(session.lines),
    )
    unplaced = tuple(
        track.position
        for track in session.release.tracks
        if track.position not in placed
    )
    return Export(example, unplaced)
