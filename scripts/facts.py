"""Print the fact each side of each record would end with, from a collection.

Usage:
    uv run python scripts/facts.py [--release <id>] [--all] [--rates]
                                   [--collection cache.json]

``--rates`` reports how many side endings each shape can speak about, which is
the rarity each shape declares. Re-run it when the catalog or the collection
changes.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime

from install_args import add_install_arguments, read_install

from now_spinning.clock import utc_now
from now_spinning.collection.release import Release, by_id
from now_spinning.facts import CATALOG, FactContext, rank
from now_spinning.history import History
from now_spinning.playback import Fact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_install_arguments(parser)
    parser.add_argument("--release", type=int, help="one release id to report on")
    parser.add_argument(
        "--all", action="store_true", help="every record in the collection"
    )
    parser.add_argument(
        "--rates", action="store_true", help="how often each shape can speak"
    )
    parser.add_argument("--top", type=int, default=3, help="facts to show per side")
    args = parser.parse_args()

    install = read_install(args)
    if install is None:
        return 1
    _, cache_path, releases, history = install
    now = utc_now()

    if args.rates:
        _rates(releases, history, now)
        return 0

    if args.release is not None:
        release = by_id(releases, args.release)
        if release is None:
            print(f"No release {args.release} in {cache_path}", file=sys.stderr)
            return 1
        _print_release(release, releases, history, now, args.top)
        return 0

    for release in releases if args.all else releases[:5]:
        _print_release(release, releases, history, now, args.top)
    return 0


def _rates(releases: list[Release], history: History, now: datetime) -> None:
    fired_counts: Counter[str] = Counter()
    endings = 0
    covered = 0
    for release in releases:
        for side in release.sides:
            endings += 1
            ranked_facts = _ranked(release, side, releases, history, now)
            covered += bool(ranked_facts)
            for fact in ranked_facts:
                fired_counts[fact.shape] += 1
    print(f"{endings} side endings across {len(releases)} records")
    if not endings:
        return
    print(f"{covered} of them have something to say ({covered / endings:.0%})\n")
    width = max(len(shape.id) for shape in CATALOG)
    for shape in CATALOG:
        count = fired_counts[shape.id]
        rate = count / endings
        print(
            f"  {shape.id.ljust(width)}  {count:4d}/{endings}  {rate:5.1%}"
            f"   declared rarity {shape.rarity:.2f}   suggests {1 - rate:.2f}"
        )


def _print_release(
    release: Release,
    releases: list[Release],
    history: History,
    now: datetime,
    top: int,
) -> None:
    print(f"{release.artist} — {release.title}")
    for side in release.sides:
        facts = _ranked(release, side, releases, history, now)
        label = f"  side {side or '-'}"
        if not facts:
            print(f"{label}: -")
            continue
        for n, fact in enumerate(facts[:top]):
            print(
                f"{label if n == 0 else ' ' * len(label)}: {fact.text}  [{fact.shape}]"
            )
    print()


def _ranked(
    release: Release,
    side: str,
    releases: list[Release],
    history: History,
    now: datetime,
) -> list[Fact]:
    """The facts the side would end with were it to end ``now``, having gone
    on then too."""
    context = FactContext(
        release=release,
        side=side,
        collection=releases,
        history=history,
        now=now,
        side_started_at=now,
    )
    return rank(context)


if __name__ == "__main__":
    sys.exit(main())
