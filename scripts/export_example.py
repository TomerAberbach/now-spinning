"""Turn a session journal into a test example (data.jsonl + expected.json).

Usage:
    uv run python scripts/export_example.py <journal.jsonl> [name]

Writes examples/<name>/ (default: the release's title, slugified):
    data.jsonl     the journal's own entries, plus the ground truth
    expected.json  the events the current pipeline emits; REVIEW THIS

How the truth is derived is `now_spinning/replay/export.py`'s business. Each
start is printed with the anchor it got. Check the ones that aren't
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
import sys
from pathlib import Path

from now_spinning.journal.reader import read
from now_spinning.journal.segments import slug_or_id
from now_spinning.replay import simulate
from now_spinning.replay.example import Anchor, load, write
from now_spinning.replay.export import derive, read_session

_NOTES = {
    Anchor.FINGERPRINT: "",
    Anchor.MISMATCH: "  (timed by a fingerprint given another title; REVIEW)",
    Anchor.BOUNDARY: "  (music onset after the gap before it; REVIEW)",
    Anchor.EXTRAPOLATED: "  (extrapolated from durations; REVIEW)",
    Anchor.MANUAL: "  (reviewed, kept)",
    Anchor.LEGACY: "  (reviewed before anchors were recorded, kept)",
}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    journal_path = Path(sys.argv[1])
    try:
        session = read_session(list(read(journal_path)))
    except ValueError as error:
        raise SystemExit(f"{journal_path}: {error}") from None

    release = session.release
    name = (
        sys.argv[2]
        if len(sys.argv) > 2
        else slug_or_id(release.title, release.discogs_id)
    )
    out_dir = Path("examples") / name
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "data.jsonl"

    previous = load(data_path) if data_path.exists() else None
    export = derive(session, previous)
    example = export.example

    for position in export.unplaced:
        print(
            f"  {position}: NOT PLACED; nothing identified it, no gap was seen "
            "before it and no duration to run out from; add a "
            "truth.track_start by hand"
        )
    for start in example.track_starts:
        print(f"  {start.t:8.1f}s  {start.position}{_NOTES[start.anchor]}")

    if example.noise_floor_dbfs is None:
        print(
            "\n  no noise floor recorded; the replay learns its own, and "
            "reads the first side's gaps as the needle being lifted"
        )
    else:
        print(f"\n  noise floor {example.noise_floor_dbfs:.1f} dBFS")

    write(data_path, example, header=session.header)

    print("\nSimulating the pipeline for expected.json...")
    (out_dir / "expected.json").write_text(
        json.dumps(asyncio.run(simulate(load(data_path))), indent=2) + "\n"
    )

    print(f"\nWrote {data_path} and {out_dir}/expected.json")
    print("REVIEW expected.json; it asserts what the pipeline should emit.")
    print("Run the example tests with: scripts/test tests/test_examples.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
