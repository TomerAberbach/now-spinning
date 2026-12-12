from __future__ import annotations

import gzip
import io
import shutil
import tarfile
import zlib
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from pathlib import Path

from .collection.durations import duration_cache_path
from .config import Config, parse_config
from .files import replace_durably
from .history.files import is_month_file_name, month_files

SUFFIX = ".tar.gz"


def backup_name(at: datetime) -> str:
    return f"now-spinning-{at.strftime('%Y%m%d-%H%M%S')}{SUFFIX}"


@dataclass(frozen=True)
class Backup:
    """The files that can't be fetched again, apart from the keys, which must
    not leave the machine with them."""

    config: bytes
    months: dict[str, bytes]
    """The history files by name."""
    durations: bytes | None
    """The observed durations, or None where none were observed."""

    @property
    def is_empty(self) -> bool:
        """Whether it holds only the config."""
        return not self.months and self.durations is None

    def packed(self) -> bytes:
        """The backup as a gzipped tar. Its layout is the starting config's,
        wherever this config keeps the files."""
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz", compresslevel=6) as tar:
            _add(tar, _CONFIG, self.config)
            if self.durations is not None:
                _add(tar, _DURATIONS, self.durations)
            for name, contents in self.months.items():
                _add(tar, f"{_HISTORY}{name}", contents)
        return packed.getvalue()


_CONFIG = "config.toml"
_DURATIONS = "cache/durations.json"
_HISTORY = "history/"


def _add(tar: tarfile.TarFile, name: str, contents: bytes) -> None:
    member = tarfile.TarInfo(name)
    member.size = len(contents)
    tar.addfile(member, io.BytesIO(contents))


def back_up(config: Config, config_path: Path) -> Backup:
    durations_path = duration_cache_path(config.cache_dir)
    return Backup(
        config=config_path.read_bytes(),
        months={
            path.name: path.read_bytes() for path in month_files(config.history.dir)
        },
        durations=durations_path.read_bytes() if durations_path.exists() else None,
    )


class UnusableBackup(ValueError):
    """The bytes are no backup, or not one this version can restore whole."""


def unpacked(packed: bytes) -> Backup:
    """Raises UnusableBackup for a backup that was cut short."""
    try:
        # Whole before tarfile reads it, because tarfile takes a tar cut
        # short between two files as complete.
        contents = _members(gzip.decompress(packed))
    except (OSError, EOFError, zlib.error, tarfile.TarError) as error:
        raise UnusableBackup(f"it is damaged or is no backup ({error})") from error
    config = contents.pop(_CONFIG, None)
    if config is None:
        raise UnusableBackup(f"it holds no {_CONFIG}")
    durations = contents.pop(_DURATIONS, None)
    months: dict[str, bytes] = {}
    for path, month in contents.items():
        name = path.removeprefix(_HISTORY)
        if name == path or not is_month_file_name(name):
            raise UnusableBackup(f"it holds a file unknown here: {path}")
        months[name] = month
    return Backup(config=config, months=months, durations=durations)


def _members(unzipped: bytes) -> dict[str, bytes]:
    contents: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(unzipped), mode="r:") as tar:
        for member in tar:
            file = tar.extractfile(member) if member.isreg() else None
            if file is None:
                raise UnusableBackup(f"{member.name} is not a file")
            contents[member.name] = file.read()
    return contents


class HistoryInTheWay(ValueError):
    def __init__(self, paths: list[Path]):
        super().__init__(
            "there is other history or observed durations at "
            f"{', '.join(map(str, paths))}. Move them away first"
        )
        self.paths = paths


def restore(backup: Backup, current: Config, config_path: Path) -> Path | None:
    """Writes the backup's files where its own config keeps them, and returns
    where the config it replaced was moved, or None where it replaced none.
    ``current`` is the config at ``config_path``.

    Raises HistoryInTheWay, having written nothing, where a file would be
    overwritten with other contents, or where the backup's config would leave
    the current one's history unread. Raises ValueError where this version
    can't read the backup's config.
    """
    config_path = config_path.resolve()
    config = parse_config(backup.config.decode(), config_path.parent)
    destinations = {
        config.history.dir / name: month for name, month in backup.months.items()
    }
    if backup.durations is not None:
        destinations[duration_cache_path(config.cache_dir)] = backup.durations
    # A file already the same is let through, so a restore cut short can be
    # run again.
    missing = {
        path: contents
        for path, contents in destinations.items()
        if not _holds(path, contents)
    }
    in_the_way = [path for path in missing if path.exists()]
    in_the_way += _left_unread(current, config)
    if in_the_way:
        raise HistoryInTheWay(in_the_way)
    for path, contents in missing.items():
        replace_durably(path, contents)
    return _replace_config(config_path, backup.config)


def _left_unread(current: Config, restored: Config) -> list[Path]:
    """The files ``current`` keeps where ``restored`` does not look."""
    paths: list[Path] = []
    if current.history.dir != restored.history.dir:
        paths += month_files(current.history.dir)
    durations_path = duration_cache_path(current.cache_dir)
    if current.cache_dir != restored.cache_dir and durations_path.exists():
        paths.append(durations_path)
    return paths


def _holds(path: Path, contents: bytes) -> bool:
    return path.exists() and path.read_bytes() == contents


def _replace_config(config_path: Path, contents: bytes) -> Path | None:
    if _holds(config_path, contents):
        return None
    if not config_path.exists():
        replace_durably(config_path, contents)
        return None
    replaced_path = _unused_path(config_path)
    replace_durably(replaced_path, config_path.read_bytes())
    shutil.copymode(config_path, replaced_path)
    replace_durably(config_path, contents)
    shutil.copymode(replaced_path, config_path)
    return replaced_path


def _unused_path(config_path: Path) -> Path:
    path = config_path.with_name(f"{config_path.name}.before-restore")
    for number in count(2):
        if not path.exists():
            break
        path = config_path.with_name(f"{config_path.name}.before-restore-{number}")
    return path
