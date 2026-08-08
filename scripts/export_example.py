"""Turn a session journal into a test example (data.jsonl + expected.json).

Usage:
    uv run python scripts/export_example.py <journal.jsonl> [name]

Writes examples/<name>/ (default: the release's title, slugified):
    data.jsonl     the journal's own entries, plus the ground truth
    expected.json  the events the current pipeline emits; REVIEW THIS

Everything the session measured is used, and nothing is invented where a
measurement exists. A track's start comes from a fingerprint where the
identifier named it (exact, to a tenth of a second), from the moment music rose
out of the gap before it where it never did (as sharp as the level trace), and
only from running tracklist durations out where the session recorded neither.
Every answer is carried over too — its confidence, the album it named, a title
that isn't the tracklist's — so a replay is answered as the session was
answered rather than by an invented confident match.

Each start is printed with the anchor it got. Check the ones that aren't
`fingerprint`; correct one by editing its `truth.track_start` line and setting
its anchor to `manual`. Re-exporting is safe: a measurement may overwrite
anything, but a guess never overwrites a start someone has already reviewed.

To make an example from a session recorded before journals, or from a WAV,
replay it through the app first. `now-spinning --file side-a.wav` writes a
journal like any other process.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from now_spinning.collection.release import (
    Release,  # noqa: E402
    from_entry,  # noqa: E402
)
from now_spinning.config import Config  # noqa: E402
from now_spinning.journal import example  # noqa: E402
from now_spinning.journal.reader import read  # noqa: E402
from now_spinning.replay import simulate  # noqa: E402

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


def _level_entries(
    entries: list[dict[str, Any]],
) -> list[tuple[float, int, list[float]]]:
    return [
        (entry["t"], entry["block_ms"], entry["dbfs"])
        for entry in entries
        if entry["kind"] == "levels"
    ]


def rebase(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shift the time base so the level trace starts at zero.

    ``t`` counts from the moment the process started, and a process writes a
    succession of journals (see docs/journal.md), so a file opened hours in starts
    hours in. Everything below reads ``t`` as an offset into the trace, which
    needs the file's own origin.
    """
    level_entries = _level_entries(entries)
    origin = min(
        (t - len(dbfs) * block / 1000.0 for t, block, dbfs in level_entries),
        default=0.0,
    )
    if origin <= 0:
        return entries
    return [
        {
            key: (round(value - origin, 3) if key in _TIME_KEYS else value)
            for key, value in entry.items()
        }
        for entry in entries
    ]


_TIME_KEYS = frozenset({"t", "clip_start_t", "clip_end_t"})


def level_trace(entries: list[dict[str, Any]]) -> tuple[int, list[float]]:
    """Lay the level entries back onto the journal's own time base.

    An entry is written after its last block, so its blocks fill the span
    ending at its ``t``, and the trace has holes: the analysis loop measures
    nothing while it waits on an identify response, and none at all before it
    starts. Concatenating the entries would pull everything after a hole
    earlier than the ``truth.*`` times, which are journal times — a 12-track
    side loses half a minute that way, and every start after the first
    identification lands on the wrong track.

    A hole is filled with the level before it: the needle was still where it
    was, and the missing seconds are the ones nothing was deciding anything
    about anyway. A coarse entry — idle is traced at one level per second,
    not per block — fills its span the same way.
    """
    level_entries = _level_entries(entries)
    if not level_entries:
        return 100, []
    block_ms = min(block for _, block, _ in level_entries)
    block_s = block_ms / 1000.0
    placed: list[float | None] = [None] * round(level_entries[-1][0] / block_s)
    for t, block, dbfs in level_entries:
        stride = max(1, round(block / block_ms))
        end = round(t / block_s)
        for index, level in enumerate(dbfs):
            start = end - (len(dbfs) - index) * stride
            for offset in range(start, start + stride):
                if 0 <= offset < len(placed):
                    placed[offset] = level

    trace: list[float] = []
    held = next(level for level in placed if level is not None)
    for level in placed:
        held = level if level is not None else held
        trace.append(held)
    return block_ms, trace


def answers(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every identify answer, paired with the request that drew it.

    A response is written straight after its own request, and an acceptance
    straight after the response it acted on, so the three read off in order.
    """
    paired: list[dict[str, Any]] = []
    request: dict[str, Any] | None = None
    for entry in entries:
        kind = entry["kind"]
        if kind == "identify.request":
            request = entry
        elif kind == "identify.response" and request is not None:
            raw: dict[str, Any] = entry.get("raw") or {}
            metadata: dict[str, Any] = raw.get("metadata") or {}
            music: list[dict[str, Any]] = metadata.get("music") or []
            paired.append(
                {
                    "clip_start_t": request["clip_start_t"],
                    "clip_end_t": request["clip_end_t"],
                    "t": entry["t"],
                    "music": music[0] if music else None,
                    "position": None,
                }
            )
            request = None
        elif kind == "identify.accepted" and paired:
            paired[-1]["position"] = entry["position"]
    return paired


def fingerprinted_start(answer: dict[str, Any]) -> float | None:
    """When the matched recording began, in journal time.

    ``play_offset_ms`` is the position the recording had reached by
    ``sample_end_time_offset_ms`` into the clip — not by the end of the clip,
    and certainly not by the time the response came back. Reading it as either
    stretches every start by the seconds the identifier spent thinking, and
    disagrees with itself across a track's own retries; read this way the
    retries agree to a tenth of a second.
    """
    music: dict[str, Any] | None = answer["music"]
    if music is None or music.get("play_offset_ms") is None:
        return None
    sampled = answer["clip_start_t"] + music.get("sample_end_time_offset_ms", 0) / 1000
    return sampled - music["play_offset_ms"] / 1000


def _normalize(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def measured_starts(
    answers: list[dict[str, Any]], release: Release
) -> tuple[dict[str, float], list[tuple[float, str]]]:
    """Group the fingerprints into one measurement per recording.

    Retries measure the same start over again, so a cluster collapses to its
    median. A cluster given a title the tracklist doesn't have is not
    dropped — a hidden or untitled track is exactly the one nothing else can
    place — but it can't name its own track, so it comes back separately for
    the tracklist order to attribute.
    """
    by_position = {_normalize(t.title): t.position for t in release.tracks}
    clusters: dict[tuple[str, str], list[float]] = {}
    for answer in answers:
        start = fingerprinted_start(answer)
        if start is None:
            continue
        music: dict[str, Any] = answer["music"]
        title = music.get("title") or ""
        position = answer["position"] or by_position.get(_normalize(title))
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


def music_onsets(
    entries: list[dict[str, Any]], block_ms: int, levels: list[float]
) -> list[float]:
    """When music rose out of each gap, from the level trace itself.

    The state machine's own resume is a debounce late and moves with the
    thresholds in force at the time; walking the trace back from it to the
    last groove-quiet block puts the onset where the music actually is, and it
    lands within a tenth of a second of a fingerprint that measures the same
    track independently.
    """
    block_s = block_ms / 1000.0
    onsets: list[float] = []
    for entry in entries:
        if entry["kind"] != "state.transition" or entry["next"] != "playing":
            continue
        index = min(round(entry["t"] / block_s), len(levels) - 1)
        while index > 0 and levels[index] > _GROOVE_NOISE_MAX_DBFS:
            index -= 1
        onsets.append(round((index + 1) * block_s, 1))
    return sorted(onsets)


def noise_floor(entries: list[dict[str, Any]]) -> float | None:
    """What the noise floor had reached by the time the journal opened.

    A journal opens on a needle drop, so its level trace holds none of the
    idle the floor was learned over, and a replay left to learn one from the
    trace holds the unlearned default through the first side. Every
    transition records the floor in force, and the first of them is the
    earliest reading there is.
    """
    for entry in entries:
        if entry["kind"] == "state.transition" and entry["floor"] is not None:
            return round(entry["floor"], 1)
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
    doesn't have, which times the track exactly but takes its identity from
    the tracklist order. Only a track with none of these is extrapolated.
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


# Starts a human is answerable for: a re-export's *guess* must never
# overwrite one, however the guess was arrived at.
_REVIEWED = ("manual", "legacy")

# What a fingerprint measured itself, rather than what the tracklist order or
# the durations worked out around it.
_FINGERPRINTED = ("fingerprint", "mismatch")


def keep_reviewed_starts(
    path: Path, starts: list[tuple[float, str]], anchors: dict[str, str]
) -> tuple[list[tuple[float, str]], dict[str, str]]:
    """Carry the committed example's reviewed starts through a re-export.

    A fingerprint may overwrite anything — a measurement of where a
    recording had got to is better evidence than any guess and better than a
    stale correction. Nothing else may overwrite what someone has already
    looked at, which is what makes re-exporting an existing example safe.
    """
    if not path.exists():
        return starts, anchors
    previous = example.load(path)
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
    answers: list[dict[str, Any]], release: Release, starts: list[tuple[float, str]]
) -> list[tuple[float, example.TruthIdentification]]:
    """What the identifier said, in order, against what was playing.

    Each answer is filed under the track the finished truth says was playing
    when the clip was taken, which is the only way to file the ones named
    something else or matched nothing at all. A field equal to the tracklist's
    is left out: a report that differs in nothing but confidence says only that.
    """
    by_position = {t.position: t for t in release.tracks}
    reports: list[tuple[float, example.TruthIdentification]] = []
    for answer in answers:
        playing = example.playing_at(starts, answer["clip_end_t"])
        if playing is None:
            continue
        _, position = playing
        track = by_position[position]
        music: dict[str, Any] | None = answer["music"]
        if music is None:
            reports.append(
                (
                    answer["clip_end_t"],
                    example.TruthIdentification(position, matched=False),
                )
            )
            continue
        title = (music.get("title") or "").strip()
        album_fields: dict[str, Any] = music.get("album") or {}
        album = album_fields.get("name")
        duration_ms = music.get("duration_ms")
        reports.append(
            (
                answer["clip_end_t"],
                example.TruthIdentification(
                    position=position,
                    title=title if title != track.title else None,
                    album=album if album != release.title else None,
                    duration_ms=(
                        duration_ms if duration_ms != track.duration_ms else None
                    ),
                    confidence=music.get("score"),  # "score" is ACR's wire name
                ),
            )
        )
    return reports


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


_NOTES = {
    "fingerprint": "",
    "mismatch": "  (timed by a fingerprint given another title — REVIEW)",
    "boundary": "  (music onset after the gap before it — REVIEW)",
    "extrapolated": "  (extrapolated from durations — REVIEW)",
    "manual": "  (reviewed, kept)",
    "legacy": "  (reviewed before anchors were recorded, kept)",
}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    journal_path = Path(sys.argv[1])
    entries = rebase(list(read(journal_path)))

    releases = [e for e in entries if e["kind"] == "collection.release"]
    if not releases:
        raise SystemExit(
            f"{journal_path}: no collection.release entry — nothing was "
            "identified in this session, so there is no example to make"
        )
    # Which record played, from what the session accepted rather than from
    # how many tracklists it journaled. A song pressed on two records that
    # are both on the shelf leaves the playhead holding a reading of each,
    # and both tracklists are written down, because a replay needs them to
    # narrow the same way. Only one of them is the record on the platter.
    played = {e["release_id"] for e in entries if e["kind"] == "identify.accepted"}
    if len(played) > 1:
        raise SystemExit(
            f"{journal_path}: {len(played)} records played; an example is "
            "one record, so split the journal first"
        )
    by_id = {e["discogs_id"]: e for e in releases}
    release = from_entry(by_id[next(iter(played))] if played else releases[0])
    name = sys.argv[2] if len(sys.argv) > 2 else slugify(release.title)
    out_dir = Path("examples") / name
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "data.jsonl"

    block_ms, levels = level_trace(entries)
    if not levels:
        raise SystemExit(
            f"{journal_path}: no level trace — the session ran with "
            "[journal] levels = false"
        )

    heard = answers(entries)
    named, unnamed = measured_starts(heard, release)
    starts, anchors = place_tracks(
        release, named, unnamed, music_onsets(entries, block_ms, levels)
    )
    starts, anchors = keep_reviewed_starts(data_path, starts, anchors)

    placed = {p for _, p in starts}
    for track in release.tracks:
        if track.position not in placed:
            print(
                f"  {track.position}: NOT PLACED — nothing identified it, no "
                "gap was seen before it and no duration to run out from; add "
                "a truth.track_start by hand"
            )
    for start, position in starts:
        print(f"  {start:8.1f}s  {position}{_NOTES[anchors[position]]}")

    floor_dbfs = noise_floor(entries)
    if floor_dbfs is None:
        print(
            "\n  no noise floor recorded — the replay learns its own, and "
            "reads the first side's gaps as the needle being lifted"
        )
    else:
        print(f"\n  noise floor {floor_dbfs:.1f} dBFS")

    header = [e for e in entries if e["kind"] == "session.started"]
    built = example.Example(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=starts,
        anchors=anchors,
        identifications=identifications(heard, release, starts),
        noise_floor_dbfs=floor_dbfs,
    )
    example.write(data_path, built, header=header)

    print("\nSimulating the pipeline for expected.json...")
    (out_dir / "expected.json").write_text(
        json.dumps(asyncio.run(simulate(example.load(data_path))), indent=2) + "\n"
    )

    print(f"\nWrote {data_path} and {out_dir}/expected.json")
    print("REVIEW expected.json — it asserts what the pipeline should emit.")
    print("Run the example tests with: uv run pytest tests/test_examples.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
