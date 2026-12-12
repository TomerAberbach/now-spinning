from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from now_spinning.collection.cache import release_cache_path
from now_spinning.collection.reader import CollectionRead, CollectionReader
from now_spinning.collection.release import Release
from now_spinning.config import DEFAULT_CONFIG_NAME, Config, in_one_line, load_config
from now_spinning.history import History
from now_spinning.history import read as read_history


def add_install_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config")
    parser.add_argument("--collection", type=Path, help="a collection cache to read")
    parser.add_argument("--history", type=Path, help="a history directory to read")


@dataclass(frozen=True)
class OfflineInstall:
    config: Config
    releases_path: Path
    releases: Sequence[Release]
    history: History


def read_install(args: argparse.Namespace) -> OfflineInstall | None:
    config = install_config(args.config)
    releases_path: Path = args.collection or release_cache_path(config.cache_dir)
    read = CollectionReader(
        config.cache_dir,
        works=config.musicbrainz.enabled,
        releases_path=releases_path,
    ).read()
    if read == CollectionRead():
        print(f"No collection cache at {releases_path}", file=sys.stderr)
        return None
    return OfflineInstall(
        config,
        releases_path,
        read.releases,
        read_history(args.history or config.history.dir),
    )


def install_config(path: str | Path | None) -> Config:
    """The config named, or the one in the working directory if there is one.
    Exits when the config named is missing, or when either can't be used."""
    try:
        return load_config(DEFAULT_CONFIG_NAME if path is None else path)
    except FileNotFoundError as error:
        if path is None:
            return Config()
        sys.exit(str(error))
    except (OSError, ValueError) as error:
        sys.exit(f"The config can't be used: {in_one_line(error)}")
