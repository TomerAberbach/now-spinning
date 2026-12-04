"""Print a session journal as a timeline.

Usage:
    uv run python scripts/debug/read_journal.py <journal.jsonl> [--levels] [--raw]
                                          [--from T] [--to T]

The level trace is dropped unless --levels is given. An identify.returned is
expanded into its ranked identifications and a collection.release into its
tracklist.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from now_spinning.collection.release import release_of
from now_spinning.identify import identifications_in
from now_spinning.journal.entries import (
    CollectionRelease,
    IdentifyReturned,
    Levels,
    parse,
)
from now_spinning.journal.reader import read
from now_spinning.journal.writer import RESERVED


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--levels", action="store_true", help="keep the level trace")
    parser.add_argument("--raw", action="store_true", help="print every field")
    parser.add_argument("--from", dest="start", type=float, default=None)
    parser.add_argument("--to", dest="end", type=float, default=None)
    args = parser.parse_args()

    shown = 0
    dropped = 0
    for raw_line in read(args.journal):
        t = raw_line.get("t", 0.0)
        if args.start is not None and t < args.start:
            continue
        if args.end is not None and t > args.end:
            continue
        kind = raw_line.get("kind", "?")
        if kind in _BULK and not args.levels:
            dropped += 1
            continue
        shown += 1
        print(f"{t:8.1f}  {kind}{_rest(raw_line, raw=args.raw)}")
        if not args.raw:
            for extra in _expanded(raw_line):
                print(extra)

    if dropped:
        print(
            f"\n({shown} entries; {dropped} level entries hidden, --levels shows them)"
        )
    return 0


_BULK = {Levels.kind}


def _rest(raw_line: dict[str, Any], *, raw: bool) -> str:
    fields = {k: v for k, v in raw_line.items() if k not in RESERVED}
    if not raw:
        fields = {k: v for k, v in fields.items() if k not in ("config", "raw")}
    formatted = json.dumps(fields, ensure_ascii=False)
    return "" if formatted == "{}" else f" {formatted}"


def _expanded(raw_line: dict[str, Any]) -> list[str]:
    try:
        entry = parse(raw_line)
    except ValueError:
        # An older version wrote it without a field of today's.
        return []
    match entry:
        case IdentifyReturned() as identify_returned:
            return _format_returned(identify_returned)
        case CollectionRelease() as collection_release:
            return _format_release(collection_release)
        case _:
            return []


def _format_returned(identify_returned: IdentifyReturned) -> list[str]:
    identifications = identifications_in(identify_returned.raw)
    if not identifications:
        return ["    (no identifications)"]
    return [
        f"    {identification.confidence!s:>3}  {identification.artist[:34]:36} "
        f"{identification.title[:40]!r}  duration={identification.duration_ms} "
        f"offset={identification.play_offset_ms}"
        for identification in identifications
    ]


def _format_release(collection_release: CollectionRelease) -> list[str]:
    release = release_of(collection_release)
    lines = [f"    {release.name}"]
    for track in release.tracks:
        credits = ", ".join(track.artists)
        lines.append(
            f"      {track.position:4} {track.title[:38]!r:40} {track.duration_ms}"
            + (f"  [{credits}]" if credits else "")
        )
    return lines


if __name__ == "__main__":
    sys.exit(main())
