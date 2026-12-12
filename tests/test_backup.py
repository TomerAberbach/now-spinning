import gzip
import io
import stat
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from now_spinning.backup import (
    Backup,
    HistoryInTheWay,
    UnusableBackup,
    back_up,
    backup_name,
    restore,
    unpacked,
)
from now_spinning.config import load_config, parse_config

BACKUP = Backup(
    config=b"[history]\nenabled = true\n",
    months={"2026-08.jsonl": b'{"kind": "listen"}\n', "2026-09.jsonl": b"{}\n"},
    durations=b'{"1": {}}',
)


def test_a_backup_is_named_after_its_moment() -> None:
    name = backup_name(datetime(2026, 12, 12, 14, 15, 0, tzinfo=UTC))

    assert name == "now-spinning-20261212-141500.tar.gz"


def test_a_backup_holds_the_files_from_where_the_config_keeps_them(
    tmp_path: Path,
) -> None:
    config = b'cache_dir = "kept"\n[history]\ndir = "heard"\n'
    config_path = written(tmp_path / "config.toml", config)
    written(tmp_path / "heard/2026-08.jsonl", b"{}\n")
    written(tmp_path / "kept/durations.json", b"{}")

    backup = back_up(load_config(config_path), config_path)

    assert backup == Backup(config, {"2026-08.jsonl": b"{}\n"}, b"{}")


def test_a_backup_leaves_out_the_keys(tmp_path: Path) -> None:
    config_path = written(tmp_path / "config.toml", b"")
    written(tmp_path / ".env", b"DISCOGS_TOKEN=hunter2\n")
    written(tmp_path / "history/2026-08.jsonl", b"{}\n")

    packed = back_up(load_config(config_path), config_path).packed()

    assert b"hunter2" not in gzip.decompress(packed)


@pytest.mark.parametrize(
    "backup",
    [BACKUP, Backup(config=b"", months={}, durations=None)],
    ids=["full", "nothing observed"],
)
def test_a_packed_backup_unpacks_to_the_same(backup: Backup) -> None:
    assert unpacked(backup.packed()) == backup


@pytest.mark.parametrize(
    "packed",
    [b"", b"not a backup", BACKUP.packed()[:-20]],
    ids=["empty", "another file", "cut short"],
)
def test_a_damaged_backup_is_refused(packed: bytes) -> None:
    with pytest.raises(UnusableBackup):
        unpacked(packed)


@pytest.mark.parametrize(
    "names",
    [
        ["history/2026-08.jsonl"],
        ["config.toml", "cache/new.json"],
        ["config.toml", "history/../../2026-08.jsonl"],
    ],
    ids=["no config", "a file unknown here", "a path out of the history"],
)
def test_an_archive_that_is_no_backup_is_refused(names: list[str]) -> None:
    with pytest.raises(UnusableBackup):
        unpacked(archive_of(names))


def test_a_restore_writes_where_the_backed_up_config_keeps_its_files(
    tmp_path: Path,
) -> None:
    config = b'cache_dir = "kept"\n[history]\ndir = "heard"\n'
    backup = Backup(config, {"2026-08.jsonl": b"{}\n"}, b"[]")

    restored(backup, tmp_path)

    assert (tmp_path / "config.toml").read_bytes() == config
    assert (tmp_path / "heard/2026-08.jsonl").read_bytes() == b"{}\n"
    assert (tmp_path / "kept/durations.json").read_bytes() == b"[]"


def test_a_restore_keeps_every_config_it_replaces(tmp_path: Path) -> None:
    config_path = written(tmp_path / "config.toml", b"# first\n")
    first_path = restored(BACKUP, tmp_path)
    config_path.write_bytes(b"# second\n")

    second_path = restored(BACKUP, tmp_path)

    assert first_path is not None
    assert second_path is not None
    assert first_path.read_bytes() == b"# first\n"
    assert second_path.read_bytes() == b"# second\n"


def test_a_restored_config_is_as_private_as_the_one_it_replaces(
    tmp_path: Path,
) -> None:
    config_path = written(tmp_path / "config.toml", b"# mine\n")
    config_path.chmod(0o600)

    replaced_path = restored(BACKUP, tmp_path)

    assert replaced_path is not None
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(replaced_path.stat().st_mode) == 0o600


@pytest.mark.parametrize("name", ["history/2026-12.jsonl", "cache/durations.json"])
def test_a_restore_that_would_leave_history_unread_is_refused(
    name: str, tmp_path: Path
) -> None:
    unread_path = written(tmp_path / name, b"{}")
    elsewhere = b'cache_dir = "kept"\n[history]\ndir = "heard"\n'

    with pytest.raises(HistoryInTheWay) as refused:
        restored(Backup(elsewhere, {}, None), tmp_path)

    assert refused.value.paths == [unread_path]


@pytest.mark.parametrize("name", ["history/2026-09.jsonl", "cache/durations.json"])
def test_a_restore_that_would_overwrite_writes_nothing(
    name: str, tmp_path: Path
) -> None:
    existing_path = written(tmp_path / name, b"newer")

    with pytest.raises(HistoryInTheWay) as refused:
        restored(BACKUP, tmp_path)

    assert refused.value.paths == [existing_path]
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [existing_path]


def test_a_restore_cut_short_can_be_run_again(tmp_path: Path) -> None:
    written(tmp_path / "history/2026-08.jsonl", BACKUP.months["2026-08.jsonl"])

    restored(BACKUP, tmp_path)

    assert (tmp_path / "history/2026-09.jsonl").exists()


def test_a_restore_leaves_months_the_backup_lacks(tmp_path: Path) -> None:
    later_path = written(tmp_path / "history/2026-12.jsonl", b"later")

    restored(BACKUP, tmp_path)

    assert later_path.read_bytes() == b"later"


def test_a_config_this_version_cannot_read_is_refused(tmp_path: Path) -> None:
    backup = Backup(b"from_the_future = 1\n", {"2026-08.jsonl": b"{}\n"}, None)

    with pytest.raises(ValueError, match="from_the_future"):
        restored(backup, tmp_path)

    assert list(tmp_path.iterdir()) == []


def restored(backup: Backup, directory: Path) -> Path | None:
    return restore(backup, parse_config("", directory), directory / "config.toml")


def written(path: Path, contents: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    return path


def archive_of(names: list[str]) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        for name in names:
            archive.addfile(tarfile.TarInfo(name))
    return packed.getvalue()
