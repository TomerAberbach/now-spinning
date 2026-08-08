"""Print what would be suggested next, from a collection and a history.

Usage:
    uv run python scripts/recommend.py [--after <release-id>] [--top 10]
                                       [--collection cache.json] [--history dir]
                                       [--seed 2026-08-10]

The ranking is a pure function of the shelf, the history and the record that
just finished, so what it would say can be asked without a turntable and
without waiting for a record to end. Which is the question behind every
change to it: does it suggest something sensible after this record, and does
it still suggest something sensible after the ones that already worked?

Both inputs come from the install by default (the config's collection cache
and journal directory's sibling history), or from paths named here. With no
--after the ranking is by the history alone, which is what "what now" asks
before anything has played.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from now_spinning.collection.release import Release, from_entry
from now_spinning.config import Config, load_config
from now_spinning.notify.history import read
from now_spinning.recommend import Suggestion, rank


def _releases(path: Path) -> list[Release]:
    """The shelf, out of the collection cache a session wrote."""
    payload: Any = json.loads(path.read_text(encoding="utf-8"))
    listed: Any = (
        cast("dict[str, Any]", payload).get("releases", payload)
        if isinstance(payload, dict)
        else payload
    )
    releases = cast("list[dict[str, Any]]", listed)
    # The cache names a release's tracks where an entry names its tracklist.
    return [from_entry({**r, "tracklist": r.get("tracks", [])}) for r in releases]


def _config(path: str) -> Config:
    try:
        return load_config(path)
    except FileNotFoundError:
        # Nothing here needs a configured install: both inputs can be named.
        return Config()


def _rows(suggestions: list[Suggestion]) -> list[list[str]]:
    return [
        [
            f"{n}.",
            f"{s.release.artist} — {s.release.title}"[:52],
            _last_played(s),
            f"{s.affinity:.2f}",
            "-" if s.release.rating is None else "*" * s.release.rating,
            "-" if not s.fits_hour else f"{s.fits_hour:.0%}",
            ", ".join(s.shared[:3]) or "-",
            "suggested lately" if s.held_back else "",
        ]
        for n, s in enumerate(suggestions, start=1)
    ]


def _last_played(suggestion: Suggestion) -> str:
    """When it last played, and whether that is known or only bounded."""
    if suggestion.last_played is None:
        return "unknown"
    day = suggestion.last_played.date().isoformat()
    return day if suggestion.observed else f"< {day}"


def _print(rows: list[list[str]], headers: list[str]) -> None:
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    for row in [headers, *rows]:
        print(
            "  ".join(
                cell.ljust(width) for cell, width in zip(row, widths, strict=True)
            ).rstrip()
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--collection", type=Path, help="a collection cache to read")
    parser.add_argument("--history", type=Path, help="a history directory to read")
    parser.add_argument(
        "--after", type=int, help="the release id that just finished playing"
    )
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument(
        "--seed", default="", help="what decides the order nothing else does"
    )
    args = parser.parse_args()

    config = _config(args.config)
    cache = args.collection or config.discogs.cache_path
    if not cache.exists():
        print(f"No collection cache at {cache}", file=sys.stderr)
        return 1
    releases = _releases(cache)
    history = read(args.history or config.history.dir)

    just_played = next((r for r in releases if r.discogs_id == args.after), None)
    if args.after is not None and just_played is None:
        print(f"No release {args.after} in {cache}", file=sys.stderr)
        return 1

    played = len(history.records)
    began = history.began_at.date().isoformat() if history.began_at else "never"
    print(f"{len(releases)} releases, {played} of them played since {began}")
    if just_played is not None:
        print(f"after: {just_played.artist} — {just_played.title}")
    print()

    suggestions = rank(
        releases,
        history,
        just_played=just_played,
        seed=args.seed,
        now=datetime.now(UTC),
        repeat_after=timedelta(days=config.recommend.min_repeat_interval_days),
    )
    _print(
        _rows(suggestions[: args.top]),
        ["", "record", "last played", "affinity", "rated", "hour", "shares", ""],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
