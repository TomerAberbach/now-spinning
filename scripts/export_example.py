"""Turn a session WAV into a test example (data.json + expected.json).

Usage:
    uv run python scripts/export_example.py <session.wav> <release_id> [name]

Writes examples/<name>/ (default: the WAV's basename):
    data.json      level trace + release tracklist + inferred track starts
    expected.json  emitted events per the current pipeline; REVIEW THIS

Stores only derived level data, never audio, so examples are safe to commit.
Aligning the detected gaps against the tracklist durations infers track starts
(dynamic programming, robust to false gaps and imprecise Discogs durations);
double-check them if expected.json looks wrong.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np

from record_keeper.audio.levels import NoiseFloorTracker, band_rms_dbfs
from record_keeper.config import StateConfig
from record_keeper.models import State
from record_keeper.state.machine import (
    _TRACK_END_GAP_WINDOW,
    _TRACK_END_MUSIC_MAX_FRACTION,
    StateMachine,
)

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from replay import simulate  # noqa: E402

BLOCK_MS = 100


def wav_levels(path: str) -> list[float]:
    with wave.open(path) as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        data = data.reshape(-1, w.getnchannels())
    block = int(rate * BLOCK_MS / 1000)
    return [
        round(float(band_rms_dbfs(data[i : i + block], rate)), 1)
        for i in range(0, len(data) - block, block)
    ]


def fetch_release(release_id: int) -> dict:
    import requests

    response = requests.get(
        f"https://api.discogs.com/releases/{release_id}",
        headers={"User-Agent": "RecordKeeper/0.1"},
        timeout=10,
    )
    response.raise_for_status()
    payload = response.json()
    return {
        "discogs_id": release_id,
        "title": payload["title"],
        "artist": ", ".join(a["name"] for a in payload["artists"]),
        "tracklist": [
            {
                "position": t["position"],
                "title": t["title"],
                "duration": t["duration"],
            }
            for t in payload["tracklist"]
            if t.get("position")
        ],
    }


def machine_pass(levels: list[float]) -> list[tuple[float, str, str]]:
    """Run the raw state machine (no tracker) to find the session's shape."""
    cfg = StateConfig()
    machine = StateMachine(cfg)
    floor = NoiseFloorTracker(quiet_threshold_dbfs=cfg.silence_threshold_dbfs)
    transitions = []
    for i, level in enumerate(levels):
        t = i * BLOCK_MS / 1000.0
        f = (
            floor.update(level)
            if machine.state in {State.IDLE, State.STOPPED}
            else floor.floor_dbfs
        )
        tr = machine.step(level, f, t)
        if tr is not None:
            transitions.append((t, tr.prev.value, tr.next.value))
    return transitions


def split_sides(transitions) -> list[dict]:
    """Group transitions into sides: first-music time, resumes, end-of-music."""
    sides = []
    side = None
    for t, prev, nxt in transitions:
        if nxt == "playing" and side is None:
            side = {"start": t, "resumes": [], "end": None}
        elif nxt == "playing" and prev == "silence":
            side["resumes"].append(t)
        elif nxt in ("stopped", "idle", "run_out_groove") and side is not None:
            # The first departure that never resumed ends the side; the gap
            # start, from the last resume, marks the end of music.
            side["end"] = t
            sides.append(side)
            side = None
    if side is not None:
        side["end"] = None
        sides.append(side)
    return sides


def loose_gap_resumes(levels: list[float]) -> list[float]:
    """Resumes after music-density collapses, per the machine's near-track-end
    rule. The strict rules miss short, noisy gaps the real pipeline catches
    (the tracker arms this rule there), leaving the alignment to extrapolate
    boundaries the session actually shows. Scanning the whole trace over-fires;
    quiet passages mid-track can collapse too. But a false candidate just costs
    the DP its deviation and loses.

    Returns the time of the first music frame after each collapse.
    """
    cfg = StateConfig()
    window = int(_TRACK_END_GAP_WINDOW * 1000 / BLOCK_MS)
    music = [level >= cfg.music_threshold_dbfs for level in levels]
    resumes = []
    in_gap = False
    hits = 0
    for i, m in enumerate(music):
        hits += m
        if i < window:
            continue
        hits -= music[i - window]
        if not in_gap and hits / window <= _TRACK_END_MUSIC_MAX_FRACTION:
            in_gap = True
        elif in_gap and m:
            resumes.append(i * BLOCK_MS / 1000.0)
            in_gap = False
    return resumes


# Seconds-equivalent cost of placing a boundary with no detected gap (a
# gapless segue): a detected gap within this deviation of its expected spot
# beats extrapolating; farther away, extrapolating wins.
_EXTRAPOLATION_PENALTY = 12.0


def align_track_starts(side: dict, tracks: list) -> list[tuple[float, str, bool]]:
    """Place each track boundary at a detected gap or extrapolate it.

    Detected gaps include false ones (quiet passages) and miss gapless segues,
    and Discogs durations are approximate. So assign boundaries globally: each
    is either a detected resume (costing its deviation from the duration-
    expected spot) or extrapolated at the expected spot (costing a fixed
    penalty), minimizing total cost via DP.

    Returns (time, position, extrapolated) triples.
    """
    durations = [(t.duration_ms or 0) / 1000.0 for t in tracks]
    candidates = side["resumes"]
    n = len(tracks)
    if n == 1:
        return [(side["start"], tracks[0].position, False)]

    # Anchors are the real time points a run of extrapolations hangs off:
    # anchor 0 is the side start; anchor i+1 is candidates[i].
    def anchor_time(a: int) -> float:
        return side["start"] if a == 0 else candidates[a - 1]

    def expected(a: int, from_track: int, k: int) -> float:
        """Expected time of boundary k, extrapolating from anchor a placed
        at boundary ``from_track`` (boundary k = start of tracks[k])."""
        return anchor_time(a) + sum(durations[from_track:k])

    # dp[(k, a)] = min cost with boundary k real at anchor a (a >= 1);
    # (0, 0) is the fixed side start. Boundaries between real ones are
    # extrapolated from the earlier anchor.
    inf = float("inf")
    dp: dict[tuple[int, int], float] = {(0, 0): 0.0}
    back: dict[tuple[int, int], tuple[int, int]] = {}
    for k in range(1, n):
        for a in range(1, len(candidates) + 1):
            best_cost, best_prev = inf, None
            for (m, prev_a), prior in list(dp.items()):
                if m >= k or prev_a >= a:
                    continue
                deviation = abs(anchor_time(a) - expected(prev_a, m, k))
                cost = prior + _EXTRAPOLATION_PENALTY * (k - m - 1) + deviation
                if cost < best_cost:
                    best_cost, best_prev = cost, (m, prev_a)
            if best_prev is not None:
                dp[(k, a)] = best_cost
                back[(k, a)] = best_prev

    def closing_cost(k: int, a: int) -> float:
        """Extrapolate boundaries after the last real one and close the side."""
        cost = _EXTRAPOLATION_PENALTY * (n - 1 - k)
        if side["end"] is not None:
            cost += abs(side["end"] - expected(a, k, n))
        return cost

    final_key = min(dp, key=lambda key: dp[key] + closing_cost(*key))

    # Walk back the chain of real boundaries, then fill in extrapolations.
    real: dict[int, int] = {}
    key = final_key
    while key != (0, 0):
        real[key[0]] = key[1]
        key = back[key]

    starts = [(side["start"], tracks[0].position, False)]
    last_anchor, last_k = 0, 0
    for k in range(1, n):
        if k in real:
            last_anchor, last_k = real[k], k
            starts.append((anchor_time(last_anchor), tracks[k].position, False))
        else:
            starts.append(
                (round(expected(last_anchor, last_k, k), 1), tracks[k].position, True)
            )
    return starts


def refine_with_loose_gaps(
    side: dict,
    tracks: list,
    starts: list[tuple[float, str, bool]],
    loose: list[float],
) -> list[tuple[float, str, bool]]:
    """Re-align with loose-rule resumes admitted near extrapolated boundaries.

    Trust loose candidates only where the strict alignment had to extrapolate,
    and only within the deviation at which a candidate can beat extrapolation.
    This mirrors the pipeline, which arms the loose rule only near an expected
    track end. Admitting them everywhere lets quiet passages hijack the
    alignment, catastrophically so on duration-less tracklists where every
    deviation cost degenerates.
    """
    if not all(t.duration_ms for t in tracks):
        # Without durations, no expected spot exists to judge a candidate
        # against, and the alignment costs degenerate too.
        return starts
    end = side["end"] if side["end"] is not None else float("inf")
    admitted = []
    for expected_t, _, extrapolated in starts:
        near = [
            c
            for c in loose
            if side["start"] < c < end
            and abs(c - expected_t) < _EXTRAPOLATION_PENALTY
            and all(abs(c - r) > _TRACK_END_GAP_WINDOW * 2 for r in side["resumes"])
        ]
        if extrapolated and near:
            # Only the nearest: a quiet intro right after the real gap keeps
            # re-collapsing, and those extra resumes would offer the DP wrong
            # spots that its side-end closing cost can prefer.
            admitted.append(min(near, key=lambda c: abs(c - expected_t)))
    if not admitted:
        return starts
    refined = dict(side, resumes=sorted({*side["resumes"], *admitted}))
    return align_track_starts(refined, tracks)


def main() -> int:
    wav_path = sys.argv[1]
    release_id = int(sys.argv[2])
    name = sys.argv[3] if len(sys.argv) > 3 else Path(wav_path).stem

    from record_keeper.catalog.tracklist import build_tracks

    print(f"Computing levels from {wav_path}...")
    levels = wav_levels(wav_path)
    print(f"Fetching Discogs release {release_id}...")
    release = fetch_release(release_id)
    tracks = build_tracks(release["tracklist"])

    print("Inferring track starts...")
    sides = split_sides(machine_pass(levels))
    loose = loose_gap_resumes(levels)
    letters = sorted({t.side for t in tracks})
    if len(sides) > len(letters):
        raise SystemExit(
            f"detected {len(sides)} sides but the tracklist has only "
            f"{len(letters)} ({letters}); check the recording for a false side break"
        )
    if len(sides) < len(letters):
        # A multi-disc release rarely gets played through in one sitting; the
        # sides recorded are taken to be the first ones on the tracklist.
        print(
            f"  note: {len(sides)} sides recorded of {len(letters)} ({letters}); "
            f"treating them as {letters[: len(sides)]}"
        )
        letters = letters[: len(sides)]
        tracks = [t for t in tracks if t.side in letters]
    aligned = []
    for side, letter in zip(sides, letters, strict=True):
        side_tracks = [t for t in tracks if t.side == letter]
        starts = align_track_starts(side, side_tracks)
        aligned += refine_with_loose_gaps(side, side_tracks, starts, loose)
    for start, position, extrapolated in aligned:
        note = "  (extrapolated from durations — REVIEW)" if extrapolated else ""
        print(f"  {start:8.1f}s  {position}{note}")

    data = {
        "source": Path(wav_path).name,
        "block_ms": BLOCK_MS,
        "release": release,
        "track_starts": [[start, position] for start, position, _ in aligned],
        "levels": levels,
    }
    out_dir = Path("examples") / name
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "data.json").write_text(json.dumps(data) + "\n")

    print("Simulating pipeline for expected.json...")
    expected = simulate(data)
    (out_dir / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")

    print(f"\nWrote {out_dir}/data.json and {out_dir}/expected.json")
    print("REVIEW expected.json — it asserts what the pipeline should emit.")
    print("Run the example tests with: uv run pytest tests/test_examples.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
