"""Print what would be suggested next, from a collection and a history.

Usage:
    uv run python scripts/suggest.py [--after <release-id>] [--top 10]
                                       [--collection cache.json] [--history dir]
                                       [--seed 2026-08-10]

With no --after the ranking is by the history alone.
"""

from __future__ import annotations

import argparse
import sys
from datetime import timedelta

from install_args import add_install_arguments, read_install

from now_spinning.clock import utc_now
from now_spinning.collection.release import by_id
from now_spinning.suggest import (
    PlayedInWindow,
    Suggestion,
    Undated,
    UnplayedInWindow,
    rank,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_install_arguments(parser)
    parser.add_argument(
        "--after", type=int, help="the release id that just finished playing"
    )
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument(
        "--seed",
        help="what decides the order nothing else does; today's date by default",
    )
    args = parser.parse_args()

    install = read_install(args)
    if install is None:
        return 1
    config, cache_path, releases, history = install

    just_played_release = by_id(releases, args.after)
    if args.after is not None and just_played_release is None:
        print(f"No release {args.after} in {cache_path}", file=sys.stderr)
        return 1

    played = len(history.plays)
    began = history.began_at.date().isoformat() if history.began_at else "never"
    print(f"{len(releases)} releases, {played} of them played since {began}")
    if just_played_release is not None:
        print(f"after: {just_played_release.artist} — {just_played_release.title}")
    print()

    suggestions = rank(
        releases,
        history,
        just_played_release=just_played_release,
        at=utc_now(),
        seed=args.seed,
        repeat_after=timedelta(days=config.suggest.min_repeat_interval_days),
    )
    _print(
        _rows(suggestions[: args.top]),
        ["", "record", "last played", "affinity", "rated", "hour", "shares", ""],
    )
    return 0


def _print(rows: list[list[str]], headers: list[str]) -> None:
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    for row in [headers, *rows]:
        print(
            "  ".join(
                cell.ljust(width) for cell, width in zip(row, widths, strict=True)
            ).rstrip()
        )


def _rows(suggestions: list[Suggestion]) -> list[list[str]]:
    return [
        [
            f"{n}.",
            f"{suggestion.release.artist} — {suggestion.release.title}"[:52],
            _last_played(suggestion),
            f"{suggestion.affinity:.2f}",
            (
                "-"
                if suggestion.release.rating is None
                else "*" * suggestion.release.rating
            ),
            "-" if not suggestion.fits_hour else f"{suggestion.fits_hour:.0%}",
            ", ".join(suggestion.shared[:3]) or "-",
            "suggested lately" if suggestion.held_back else "",
        ]
        for n, suggestion in enumerate(suggestions, start=1)
    ]


def _last_played(suggestion: Suggestion) -> str:
    match suggestion.last_played:
        case PlayedInWindow(at=at):
            return at.date().isoformat()
        case UnplayedInWindow(since=since):
            return f"< {since.date().isoformat()}"
        case Undated():
            return "unknown"


if __name__ == "__main__":
    sys.exit(main())
