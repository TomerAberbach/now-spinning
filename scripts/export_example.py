"""Turn a session journal into a test example (data.jsonl + expected.json).

Usage:
    uv run python scripts/export_example.py <journal.jsonl> [name]

Writes examples/<name>/ (default: the release's title, slugified):
    data.jsonl     the journal's own records, plus the ground truth
    expected.json  the events the current pipeline emits; REVIEW THIS

Track starts come from the session's own identifications — a fingerprint's
play offset against the moment it was taken — so most are *measured*. A track
nothing identified has no anchor and is extrapolated from tracklist durations;
those are the ones to check, and they are exactly the tracks the pipeline
missed. Correct one by editing its `truth.track_start` line and setting its
anchor to `manual`.

Re-exporting over an existing example is safe: a measurement may overwrite
anything, but a guess never overwrites a start someone has already reviewed.

To make an example from a session recorded before journals, or from a WAV,
replay it through the app first — `record-keeper -c config.toml --file
side-a.wav` writes a journal like any other run.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from record_keeper.journal import fixture  # noqa: E402
from record_keeper.journal.reader import read  # noqa: E402
from record_keeper.models import Release, Track  # noqa: E402
from tests.replay import simulate  # noqa: E402

# Two identifications of the same track this far apart are the record being
# played twice in one session, not two measurements of one playing.
_SAME_PLAY_TOLERANCE_S = 60.0


def release_from(entry: dict) -> Release:
    return Release(
        discogs_id=entry["discogs_id"],
        title=entry["title"],
        artist=entry["artist"],
        tracks=tuple(Track(**t) for t in entry["tracklist"]),
        cover_image=entry.get("cover_image"),
    )


def anchored_starts(entries: list[dict]) -> dict[str, float]:
    """Each identified track's start, measured from its play offsets.

    An identification puts the needle at ``play_offset_ms`` into the track, so
    the track began that much before the clip was taken. Re-identifications of
    the same track measure the same start again; ACR offsets carry a second or
    two of noise, so take the median of the cluster.
    """
    measured: dict[str, list[float]] = {}
    for entry in entries:
        if entry["kind"] != "identify.accepted":
            continue
        offset_ms = entry.get("play_offset_ms") or 0
        measured.setdefault(entry["position"], []).append(entry["t"] - offset_ms / 1000)

    starts = {}
    for position, times in measured.items():
        times.sort()
        # Keep the first cluster; a second one is a replay of the same side,
        # which an example doesn't try to represent.
        cluster = [t for t in times if t - times[0] <= _SAME_PLAY_TOLERANCE_S]
        starts[position] = round(cluster[len(cluster) // 2], 1)
    return starts


def acr_reports(entries: list[dict], release: Release) -> tuple[dict, dict]:
    """What ACR said about each track, where it differs from the tracklist.

    Pairs each acceptance with the response that produced it: the two are
    written back to back, an acceptance always following its own response.
    """
    titles: dict[str, str] = {}
    durations: dict[str, int] = {}
    by_position = {t.position: t for t in release.tracks}
    pending: dict | None = None
    for entry in entries:
        if entry["kind"] == "identify.response":
            pending = entry
        elif entry["kind"] == "identify.accepted" and pending is not None:
            music = ((pending.get("raw") or {}).get("metadata") or {}).get("music")
            position = entry["position"]
            track = by_position.get(position)
            if music and track is not None:
                reported = music[0]
                if reported.get("title") and reported["title"] != track.title:
                    titles[position] = reported["title"]
                # Only where the tracklist has none: there the tracker adopts
                # ACR's, and the example has to supply it or the timing model
                # replays disarmed.
                if track.duration_ms is None and reported.get("duration_ms"):
                    durations[position] = reported["duration_ms"]
            pending = None
    return titles, durations


def fill_unanchored(
    release: Release, anchored: dict[str, float]
) -> tuple[list[tuple[float, str]], dict[str, str]]:
    """Place the tracks nothing identified, by running out durations.

    Each follows the last anchored track by the durations between them. This
    is a guess and is marked one: a track no fingerprint reached is a track
    the pipeline missed, and where it really began is a question for someone
    who listens. Snapping these onto detected gaps was tried and measured
    against the reviewed examples — it placed them further out than plain
    extrapolation did.

    With no duration to run out, the track cannot be placed at all: it is
    dropped and reported, a made-up time being worse than an admitted hole.
    """
    starts: list[tuple[float, str]] = []
    anchors: dict[str, str] = {}
    last_anchor: tuple[float, int] | None = None
    for track in release.tracks:
        if track.position in anchored:
            starts.append((anchored[track.position], track.position))
            anchors[track.position] = "fingerprint"
            last_anchor = (anchored[track.position], track.index)
            continue
        if last_anchor is None:
            continue
        spanned = [
            t.duration_ms
            for t in release.tracks
            if last_anchor[1] <= t.index < track.index
        ]
        if any(d is None for d in spanned):
            continue
        starts.append((round(last_anchor[0] + sum(spanned) / 1000, 1), track.position))
        anchors[track.position] = "extrapolated"
    return sorted(starts), anchors


# Starts a human is answerable for: a re-export's *guess* must never
# overwrite one, however the guess was arrived at.
_REVIEWED = ("manual", "legacy")


def keep_reviewed_starts(
    path: Path, starts: list[tuple[float, str]], anchors: dict[str, str]
) -> tuple[list[tuple[float, str]], dict[str, str]]:
    """Carry the committed example's reviewed starts through a re-export.

    A measurement may overwrite anything — a fingerprint's play offset is
    better evidence than any guess and better than a stale correction. A
    guess may overwrite nothing that someone has already looked at, which is
    what makes re-exporting an existing example safe.
    """
    if not path.exists():
        return starts, anchors
    previous = fixture.load(path)
    reviewed = {
        position: t
        for t, position in previous.track_starts
        if previous.anchors.get(position) in _REVIEWED
    }
    kept: dict[str, tuple[float, str]] = {}
    for t, position in starts:
        if position in reviewed and anchors[position] != "fingerprint":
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


def keep_recorded_acr(
    path: Path, titles: dict[str, str], durations: dict[str, int]
) -> tuple[dict[str, str], dict[str, int]]:
    """Carry the committed example's ACR reports through a re-export.

    A journal that predates ``identify.response``, or one exported from a
    replay rather than a live session, has no responses to read these back
    out of. Dropping them would quietly disarm the timing model on a
    duration-less tracklist, so what the example already records stands
    unless this export found something for the same track.
    """
    if not path.exists():
        return titles, durations
    previous = fixture.load(path)
    return (
        {**previous.acr_titles, **titles},
        {**previous.acr_durations, **durations},
    )


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    journal_path = Path(sys.argv[1])
    entries = list(read(journal_path))

    releases = [e for e in entries if e["kind"] == "collection.release"]
    if not releases:
        raise SystemExit(
            f"{journal_path}: no collection.release record — nothing was "
            "identified in this session, so there is no example to make"
        )
    if len({e["discogs_id"] for e in releases}) > 1:
        raise SystemExit(
            f"{journal_path}: {len(releases)} releases played; an example is "
            "one record, so split the journal first"
        )
    release = release_from(releases[0])
    name = sys.argv[2] if len(sys.argv) > 2 else slugify(release.title)
    out_dir = Path("examples") / name
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "data.jsonl"

    levels: list[float] = []
    block_ms = 100
    for entry in entries:
        if entry["kind"] == "levels":
            block_ms = entry["block_ms"]
            levels.extend(entry["dbfs"])
    if not levels:
        raise SystemExit(
            f"{journal_path}: no level trace — the session ran with "
            "[journal] levels = false"
        )

    titles, durations = keep_recorded_acr(data_path, *acr_reports(entries, release))
    starts, anchors = fill_unanchored(release, anchored_starts(entries))
    starts, anchors = keep_reviewed_starts(data_path, starts, anchors)

    placed = {p for _, p in starts}
    for track in release.tracks:
        if track.position not in placed:
            print(
                f"  {track.position}: NOT PLACED — nothing identified it and "
                "no duration to run out from; add a truth.track_start by hand"
            )
    for start, position in starts:
        note = {
            "fingerprint": "",
            "manual": "  (reviewed, kept)",
            "legacy": "  (reviewed before anchors were recorded, kept)",
            "extrapolated": "  (extrapolated from durations — REVIEW)",
        }[anchors[position]]
        print(f"  {start:8.1f}s  {position}{note}")

    header = [e for e in entries if e["kind"] == "session.started"]
    example = fixture.Fixture(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=starts,
        anchors=anchors,
        acr_titles=titles,
        acr_durations=durations,
    )
    fixture.write(data_path, example, header=header)

    print("\nSimulating the pipeline for expected.json...")
    (out_dir / "expected.json").write_text(
        json.dumps(simulate(fixture.load(data_path)), indent=2) + "\n"
    )

    print(f"\nWrote {data_path} and {out_dir}/expected.json")
    print("REVIEW expected.json — it asserts what the pipeline should emit.")
    print("Run the example tests with: uv run pytest tests/test_examples.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
