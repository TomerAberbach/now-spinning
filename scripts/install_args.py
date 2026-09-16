from __future__ import annotations

import argparse
import sys
from pathlib import Path

from now_spinning.collection.cache import read_cache, release_cache_path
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
    config = _config(args.config)
    cache_path: Path = args.collection or release_cache_path(config.cache_dir)
    if not cache_path.exists():
        print(f"No collection cache at {cache_path}", file=sys.stderr)
        return None
    return (
        config,
        cache_path,
        read_cache(cache_path),
        read(args.history or config.history.dir),
    )


def _config(path: str) -> Config:
    try:
        return load_config(path)
    except FileNotFoundError:
        return Config()
