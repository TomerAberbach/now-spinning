"""Print the fact each side of each record would end with, from a collection.

Usage:
    uv run python scripts/facts.py [--release <id>] [--all] [--rates]
                                   [--collection cache.json]

Every shape is a pure function of the record, the side that just ended and
the shelf, so what a side would say can be asked without a turntable and
without waiting for a record to end. Which is the question behind every
change to the catalog: does this record say something worth reading on each
of its sides, and do the records that already read well still read well.

``--rates`` runs the whole catalog over every side of every record and
reports how many of them each shape can speak about. That is the number
each shape declares as its rarity, and this is what to re-run when the
catalog or the shelf changes.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from install_args import add_install_arguments, read_install

from now_spinning.collection.release import Release, by_id
from now_spinning.facts import CATALOG, Context, rank
from now_spinning.history import History
from now_spinning.playback import Fact


def _ranked(
    release: Release, side: str, shelf: list[Release], history: History
) -> list[Fact]:
    context = Context(
        release=release,
        side=side,
        shelf=shelf,
        plays=history.records,
        began_at=history.began_at,
    )
    return rank(context, told=history.told)


def _print_release(
    release: Release, shelf: list[Release], history: History, top: int
) -> None:
    print(f"{release.artist} — {release.title}")
    for side in release.sides:
        facts = _ranked(release, side, shelf, history)
        label = f"  side {side or '-'}"
        if not facts:
            print(f"{label}: -")
            continue
        for n, fact in enumerate(facts[:top]):
            print(
                f"{label if n == 0 else ' ' * len(label)}: {fact.text}  [{fact.shape}]"
            )
    print()


def _rates(shelf: list[Release], history: History) -> None:
    """How many side endings each shape can speak about."""
    fired: Counter[str] = Counter()
    endings = 0
    covered = 0
    for release in shelf:
        for side in release.sides:
            endings += 1
            ranked = _ranked(release, side, shelf, history)
            covered += bool(ranked)
            for fact in ranked:
                fired[fact.shape] += 1
    print(f"{endings} side endings across {len(shelf)} records")
    print(f"{covered} of them have something to say ({covered / endings:.0%})\n")
    width = max(len(shape.id) for shape in CATALOG)
    for shape in CATALOG:
        count = fired[shape.id]
        rate = count / endings
        print(
            f"  {shape.id.ljust(width)}  {count:4d}/{endings}  {rate:5.1%}"
            f"   declared rarity {shape.rarity:.2f}   suggests {1 - rate:.2f}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_install_arguments(parser)
    parser.add_argument("--release", type=int, help="one release id to report on")
    parser.add_argument("--all", action="store_true", help="every record on the shelf")
    parser.add_argument(
        "--rates", action="store_true", help="how often each shape can speak"
    )
    parser.add_argument("--top", type=int, default=3, help="facts to show per side")
    args = parser.parse_args()

    install = read_install(args)
    if install is None:
        return 1
    _, cache, shelf, history = install

    if args.rates:
        _rates(shelf, history)
        return 0

    if args.release is not None:
        release = by_id(shelf, args.release)
        if release is None:
            print(f"No release {args.release} in {cache}", file=sys.stderr)
            return 1
        _print_release(release, shelf, history, args.top)
        return 0

    for release in shelf if args.all else shelf[:5]:
        _print_release(release, shelf, history, args.top)
    return 0


if __name__ == "__main__":
    sys.exit(main())
