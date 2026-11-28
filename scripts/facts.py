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
from collections.abc import Sequence
from datetime import datetime

from install_args import add_install_arguments, read_install

from now_spinning.clock import utc_now
from now_spinning.collection.places import (
    Geography,
    Place,
    PlaceCache,
    place_cache_path,
)
from now_spinning.collection.release import Release, by_id
from now_spinning.config import Config
from now_spinning.facts import CATALOG, FactContext, fired, rank
from now_spinning.history import History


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
    releases, history = install.releases, install.history
    geography = _geography(install.config, releases)
    now = utc_now()

    if args.rates:
        _rates(releases, history, geography, now)
        return 0

    if args.release is not None:
        release = by_id(releases, args.release)
        if release is None:
            print(
                f"No release {args.release} in {install.releases_path}", file=sys.stderr
            )
            return 1
        _print_release(release, releases, history, geography, now, args.top)
        return 0

    for release in releases if args.all else releases[:5]:
        _print_release(release, releases, history, geography, now, args.top)
    return 0


def _geography(config: Config, releases: Sequence[Release]) -> Geography | None:
    """The places the process looked up already."""
    location = config.home.location
    if location is None:
        return None
    place_cache = PlaceCache(place_cache_path(config.cache_dir))
    places = place_cache.placed(
        company.discogs_id for release in releases for company in release.companies
    )
    return Geography(places, Place(*location), config.units)


def _rates(
    releases: Sequence[Release],
    history: History,
    geography: Geography | None,
    now: datetime,
) -> None:
    fired_counts: Counter[str] = Counter()
    endings = 0
    covered = 0
    for release in releases:
        for side in release.sides:
            endings += 1
            # Every shape that fires, whether or not ranking would tell it.
            fired_facts = fired(
                _context(release, side, releases, history, geography, now)
            )
            covered += bool(fired_facts)
            for fact in fired_facts:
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
    releases: Sequence[Release],
    history: History,
    geography: Geography | None,
    now: datetime,
    top: int,
) -> None:
    print(release.name)
    for side in release.sides:
        facts = rank(_context(release, side, releases, history, geography, now))
        label = f"  side {side or '-'}"
        if not facts:
            print(f"{label}: -")
            continue
        for n, fact in enumerate(facts[:top]):
            print(
                f"{label if n == 0 else ' ' * len(label)}: {fact.text}  [{fact.shape}]"
            )
    print()


def _context(
    release: Release,
    side: str,
    releases: Sequence[Release],
    history: History,
    geography: Geography | None,
    now: datetime,
) -> FactContext:
    """The side ending ``now``, having gone on then too."""
    return FactContext(
        release=release,
        side=side,
        collection=releases,
        history=history,
        now=now,
        side_started_at=now,
        geography=geography,
    )


if __name__ == "__main__":
    sys.exit(main())
