"""Keep each example's front cover beside it, for its cover screen golden.

Usage:
    uv run python scripts/example_covers.py [<example-dir> ...]

Every example under examples/ by default. An example that already keeps a cover
is skipped, and one with no front cover anywhere keeps none. The sources are
asked in the order the service asks them. Discogs serves the release document
the barcodes and the master come from without a token.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import httpx2

from now_spinning.collection.discogs.documents import normalize_release
from now_spinning.collection.musicbrainz import MusicBrainzCovers, new_pacer
from now_spinning.collection.pacing import Pacer, RateLimit
from now_spinning.collection.release import Release
from now_spinning.collection.source import FoundCover, WorkSourceUnavailable
from now_spinning.config import MusicBrainzConfig
from now_spinning.example import load
from now_spinning.files import as_object, replace_durably
from now_spinning.http import open_client

_DESCRIPTION = "Keep each example's front cover beside it."

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

COVER_NAME = "cover.jpg"
"""Where tests/notify/eink/test_eink_snapshots.py looks for it."""


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=_DESCRIPTION)
    parser.add_argument("examples", nargs="*", type=Path)
    args = parser.parse_args(argv)
    example_dirs: list[Path] = args.examples or sorted(
        path.parent for path in EXAMPLES.glob("*/data.jsonl")
    )
    covers = MusicBrainzCovers(MusicBrainzConfig(), pacer=new_pacer())
    discogs_pacer = Pacer(DISCOGS_WITHOUT_A_TOKEN)
    async with open_client(timeout_s=15) as discogs:
        try:
            for example_dir in example_dirs:
                path = example_dir / COVER_NAME
                if path.exists():
                    continue
                try:
                    release = await _release(discogs, discogs_pacer, example_dir)
                    found = await covers.front_cover(release)
                except (httpx2.HTTPError, OSError, WorkSourceUnavailable) as error:
                    print(f"{example_dir.name}: failed, {error!r}")
                    continue
                print(f"{example_dir.name}: {_outcome(release, found)}")
                if found is not None:
                    replace_durably(path, found.image)
        finally:
            await covers.aclose()
    return 0


DISCOGS_WITHOUT_A_TOKEN = RateLimit(min_request_interval_s=2.5)
"""Discogs allows 25 requests a minute without a token."""


async def _release(
    discogs: httpx2.AsyncClient, pacer: Pacer, example_dir: Path
) -> Release:
    discogs_id = load(example_dir / "data.jsonl").release.discogs_id
    response = await pacer.send(
        lambda: discogs.get(f"https://api.discogs.com/releases/{discogs_id}"),
        refused=_TOO_MANY_REQUESTS,
        retry_after_s=lambda _response, _waits: (
            DISCOGS_WITHOUT_A_TOKEN.default_retry_after_s
        ),
    )
    response.raise_for_status()
    return normalize_release(as_object(response.json()), {}, None)


_TOO_MANY_REQUESTS = 429


def _outcome(release: Release, found: FoundCover | None) -> str:
    name = f"{release.artist} - {release.title}"
    return f"{name}, via {found.via}" if found else f"{name}, no front cover"


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
