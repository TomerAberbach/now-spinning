"""Turn a session journal into a test example (data.jsonl + expected.json).

Usage:
    uv run python scripts/debug/export_example.py <journal.jsonl> [name]

Writes examples/<name>/ (default: the release's title, slugified):
    data.jsonl     the journal's own entries, plus the truth
    expected.json  the events the current pipeline emits; review it

Each start is printed with its start source. Check the ones that are not
`fingerprint`, and correct one by editing its `truth.track_start` line and
setting its source to `manual`. Re-exporting never overwrites a reviewed start.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from now_spinning.example import StartSource, load, write
from now_spinning.example.export import derive, read_journal
from now_spinning.example.replay import replay_example
from now_spinning.journal.reader import read
from now_spinning.journal.segments import slug_or_id


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    journal_path = Path(sys.argv[1])
    try:
        journal_contents = read_journal(list(read(journal_path)))
    except ValueError as error:
        raise SystemExit(f"{journal_path}: {error}") from None

    release = journal_contents.release
    name = (
        sys.argv[2]
        if len(sys.argv) > 2
        else slug_or_id(release.title, release.discogs_id)
    )
    out_dir = Path("examples") / name
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "data.jsonl"

    previous_example = load(data_path) if data_path.exists() else None
    export = derive(journal_contents, previous_example)
    example = export.example

    for position in export.unplaced:
        print(
            f"  {position}: NOT PLACED; nothing identified it, no gap was seen "
            "before it and no duration to run out from; add a "
            "truth.track_start by hand"
        )
    for track_start in example.track_starts:
        print(
            f"  {track_start.t:8.1f}s  {track_start.position}"
            f"{_NOTES[track_start.source]}"
        )

    if example.noise_floor_dbfs is None:
        print(
            "\n  no noise floor recorded; the replay adopts its own, and "
            "reads the first side's gaps as the needle being lifted"
        )
    else:
        print(f"\n  noise floor {example.noise_floor_dbfs:.1f} dBFS")

    write(data_path, example, header=journal_contents.header)

    print("\nReplaying the example for expected.json...")
    (out_dir / "expected.json").write_text(
        json.dumps(asyncio.run(replay_example(load(data_path))), indent=2) + "\n"
    )

    print(f"\nWrote {data_path} and {out_dir}/expected.json")
    print("REVIEW expected.json; it asserts what the pipeline should emit.")
    print("Run the example tests with: scripts/test tests/test_examples.py")
    return 0


_NOTES = {
    StartSource.FINGERPRINT: "",
    StartSource.UNLISTED: "  (timed by a fingerprint given another title; REVIEW)",
    StartSource.BOUNDARY: "  (music onset after the gap before it; REVIEW)",
    StartSource.EXTRAPOLATED: "  (extrapolated from durations; REVIEW)",
    StartSource.MANUAL: "  (reviewed, kept)",
    StartSource.LEGACY: "  (reviewed before start sources were recorded, kept)",
}

if __name__ == "__main__":
    sys.exit(main())
