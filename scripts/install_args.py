"""What every offline script reads from an install: the shelf and the archive.

Both come from the install by default (the config's collection cache and
history directory), or from paths named on the command line. The config is
optional, because nothing here needs a configured install once both are
named.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from now_spinning.collection.cache import read_cache
from now_spinning.collection.release import Release
from now_spinning.config import DEFAULT_CONFIG_NAME, Config, load_config
from now_spinning.history import History, read


def add_install_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=DEFAULT_CONFIG_NAME)
    parser.add_argument("--collection", type=Path, help="a collection cache to read")
    parser.add_argument("--history", type=Path, help="a history directory to read")


def read_install(
    args: argparse.Namespace,
) -> tuple[Config, Path, list[Release], History] | None:
    """The config, the cache the shelf came from, the shelf and the archive,
    or None, having said so, where there is no cache to read."""
    config = _config(args.config)
    cache: Path = args.collection or config.discogs.cache_path
    if not cache.exists():
        print(f"No collection cache at {cache}", file=sys.stderr)
        return None
    return config, cache, read_cache(cache), read(args.history or config.history.dir)


def _config(path: str) -> Config:
    try:
        return load_config(path)
    except FileNotFoundError:
        return Config()
