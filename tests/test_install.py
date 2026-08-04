"""What an install from an index amounts to: a config directory and a unit."""

import shlex
from pathlib import Path

from now_spinning.config import load_config
from now_spinning.install import service_unit, write_starting_files


def test_the_starting_files_are_written_where_the_config_was_asked_for(
    tmp_path: Path,
) -> None:
    written = write_starting_files(tmp_path / "install" / "config.toml")

    assert written == [
        tmp_path / "install" / "config.toml",
        tmp_path / "install" / ".env",
    ]


def test_what_is_written_loads(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    write_starting_files(path)

    config = load_config(path)

    assert config.journal.dir == tmp_path / "journals"


def test_settings_someone_edited_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[journal]\ndir = "mine"\n', encoding="utf-8")

    written = write_starting_files(path)

    assert written == [tmp_path / ".env"]
    assert load_config(path).journal.dir == tmp_path / "mine"


def test_the_unit_names_the_config_it_was_given(tmp_path: Path) -> None:
    unit = service_unit(tmp_path / "config.toml")

    assert f"--config {tmp_path / 'config.toml'}" in unit
    assert "@" not in unit


def test_the_unit_names_an_executable_by_absolute_path(tmp_path: Path) -> None:
    unit = service_unit(tmp_path / "config.toml")

    assert Path(_exec_start(unit)[0]).is_absolute()


def test_a_config_path_with_a_space_stays_one_argument(tmp_path: Path) -> None:
    config = tmp_path / "my configs" / "config.toml"

    unit = service_unit(config)

    assert _exec_start(unit)[-1] == str(config)


def _exec_start(unit: str) -> list[str]:
    """The unit's ExecStart, split the way systemd splits it."""
    [line] = [line for line in unit.splitlines() if line.startswith("ExecStart=")]
    return shlex.split(line.removeprefix("ExecStart="))
