"""Render a session journal as a timeline a person can read.

Usage:
    uv run python scripts/read_journal.py <journal.jsonl> [--levels] [--raw]
                                          [--from T] [--to T]

`scripts/journal` is the front door; this is what it runs once the file is
local. The level trace is dropped by default, because it is most of a journal's
bulk and a timeline is read for the decisions between the levels. Everything
else is one line per entry on the audio's own time base.

Two entries are expanded rather than printed as JSON, because they are what a
session is usually read for. An `identify.response` becomes the candidates the
identifier ranked, which is the evidence behind every acceptance. A
`collection.release` becomes its tracklist, so a position elsewhere in the
timeline resolves to a title without scrolling back.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from now_spinning.files import as_array
from now_spinning.identify.acrcloud import parse_response
from now_spinning.journal.entries import CollectionRelease, IdentifyResponse, parse
from now_spinning.journal.reader import read

# Dropped unless asked for: per-block levels are ~90% of a journal's lines.
_BULK = {"levels"}
# Never repeated on the line, being the line's own coordinates.
_COORDINATES = {"t", "seq", "kind"}


def _render_response(entry: IdentifyResponse) -> list[str]:
    candidates = parse_response(entry.raw or {})
    if not candidates:
        return ["    (no result)"]
    return [
        f"    {c.confidence!s:>3}  {c.artist[:34]:36} {c.title[:40]!r}"
        f"  duration={c.duration_ms} offset={c.play_offset_ms}"
        for c in candidates
    ]


def _render_release(entry: CollectionRelease) -> list[str]:
    lines = [f"    {entry.artist} — {entry.title}"]
    for track in entry.tracklist:
        credits = ", ".join(str(a) for a in as_array(track.get("artists")))
        lines.append(
            f"      {track.get('position'):4} {str(track.get('title'))[:38]!r:40}"
            f" {track.get('duration_ms')}" + (f"  [{credits}]" if credits else "")
        )
    return lines


def _expanded(entry: dict[str, Any]) -> list[str]:
    """The block printed under the line, for the two kinds a session is read
    for. Only those two are parsed, because a level trace is most of a
    journal and is printed as it was written."""
    match parse(entry):
        case IdentifyResponse() as response:
            return _render_response(response)
        case CollectionRelease() as release:
            return _render_release(release)
        case _:
            return []


def _rest(entry: dict[str, Any], *, raw: bool) -> str:
    fields = {k: v for k, v in entry.items() if k not in _COORDINATES}
    if not raw:
        # The config blob and the whole ACR body are pages long and are what
        # the expansions above summarize.
        fields = {k: v for k, v in fields.items() if k not in ("config", "raw")}
    rendered = json.dumps(fields, ensure_ascii=False)
    return "" if rendered == "{}" else f" {rendered}"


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
    for entry in read(args.journal):
        t = entry.get("t", 0.0)
        if args.start is not None and t < args.start:
            continue
        if args.end is not None and t > args.end:
            continue
        kind = entry.get("kind", "?")
        if kind in _BULK and not args.levels:
            dropped += 1
            continue
        shown += 1
        print(f"{t:8.1f}  {kind}{_rest(entry, raw=args.raw)}")
        if not args.raw:
            for extra in _expanded(entry):
                print(extra)

    if dropped:
        print(
            f"\n({shown} entries; {dropped} level entries hidden, --levels shows them)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
