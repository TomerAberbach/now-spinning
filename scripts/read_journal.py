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
from typing import Any, cast


def _fields(value: Any) -> dict[str, Any]:
    """A JSON object as one; anything else as empty."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _listed(value: Any) -> list[Any]:
    """A JSON array as one; anything else as empty."""
    return cast("list[Any]", value) if isinstance(value, list) else []


# Dropped unless asked for: per-block levels are ~90% of a journal's lines.
_BULK = {"levels"}
# Printed as their own block rather than as one line of JSON.
_EXPANDED = {"identify.response", "collection.release"}
# Never repeated on the line, being the line's own coordinates.
_COORDINATES = {"t", "seq", "kind"}


def _candidates(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The recordings an identify response ranked, in its own order."""
    metadata = _fields(_fields(entry.get("raw")).get("metadata"))
    return [_fields(music) for music in _listed(metadata.get("music"))]


def _artists(candidate: dict[str, Any]) -> str:
    names = (_fields(a).get("name", "") for a in _listed(candidate.get("artists")))
    return ", ".join(str(name) for name in names if name)


def _render_response(entry: dict[str, Any]) -> list[str]:
    music = _candidates(entry)
    if not music:
        return ["    (no result)"]
    return [
        f"    {c.get('score'):>3}  {_artists(c)[:34]:36} {str(c.get('title'))[:40]!r}"
        f"  duration={c.get('duration_ms')} offset={c.get('play_offset_ms')}"
        for c in music
    ]


def _render_release(entry: dict[str, Any]) -> list[str]:
    lines = [f"    {entry.get('artist')} — {entry.get('title')}"]
    for raw in _listed(entry.get("tracklist")):
        track = _fields(raw)
        credits = ", ".join(str(a) for a in _listed(track.get("artists")))
        lines.append(
            f"      {track.get('position'):4} {str(track.get('title'))[:38]!r:40}"
            f" {track.get('duration_ms')}" + (f"  [{credits}]" if credits else "")
        )
    return lines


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
    for line in args.journal.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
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
        if kind in _EXPANDED and not args.raw:
            expand = (
                _render_response if kind == "identify.response" else _render_release
            )
            for extra in expand(entry):
                print(extra)

    if dropped:
        print(
            f"\n({shown} entries; {dropped} level entries hidden, --levels shows them)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
