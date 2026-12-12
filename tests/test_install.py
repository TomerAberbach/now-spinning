import os
import shlex
import stat
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from now_spinning.config import Config, load_config
from now_spinning.install import (
    NoInstall,
    how_to_run,
    service_unit,
    web_unit,
    write_starting_files,
)


def test_the_starting_files_are_written_where_the_config_was_asked_for(
    tmp_path: Path,
) -> None:
    written_paths = write_starting_files(tmp_path / "install" / "config.toml")

    assert written_paths == [
        tmp_path / "install" / "config.toml",
        tmp_path / "install" / ".env",
    ]


def test_only_the_owner_can_read_the_keys(tmp_path: Path) -> None:
    write_starting_files(tmp_path / "config.toml")

    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600


def test_what_is_written_loads(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    write_starting_files(path)

    config = load_config(path)

    assert config.journal.dir == tmp_path / "journals"


def test_settings_someone_edited_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[journal]\ndir = "mine"\n', encoding="utf-8")

    written_paths = write_starting_files(path)

    assert written_paths == [tmp_path / ".env"]
    assert load_config(path).journal.dir == tmp_path / "mine"


def test_the_starting_config_repeats_the_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    write_starting_files(path)
    template = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = Config().dump()

    drifted = {
        key: (value, default)
        for key, value, default in _settings_beside_defaults(template, defaults)
        if not key.endswith(".enabled")
        and key not in _RECOMMENDATIONS
        and value != default
    }

    assert drifted == {}


def _settings_beside_defaults(
    template: dict[str, Any], defaults: dict[str, Any]
) -> list[tuple[str, Any, Any]]:
    """Every setting in the template, top-level or in a section, beside the
    default it repeats."""
    settings: list[tuple[str, Any, Any]] = []
    for key, value in template.items():
        if isinstance(value, dict):
            section = cast(dict[str, Any], value)
            settings += [
                (f"{key}.{name}", setting, defaults[key][name])
                for name, setting in section.items()
            ]
        else:
            settings.append((key, value, defaults[key]))
    return settings


_RECOMMENDATIONS = {"audio.device", "web.port", "webhook.url"}


def test_the_unit_names_the_config_it_was_given(tmp_path: Path) -> None:
    unit = service_unit(_config_at(tmp_path / "config.toml"))

    assert f"--config {tmp_path / 'config.toml'}" in unit
    assert "@" not in unit


def test_the_web_unit_serves_the_config_it_was_given(tmp_path: Path) -> None:
    unit = web_unit(_config_at(tmp_path / "config.toml"))

    assert _exec_start(unit)[-3:] == ["--config", str(tmp_path / "config.toml"), "web"]
    assert "@" not in unit


def test_the_web_unit_may_listen_on_a_port_below_1024(tmp_path: Path) -> None:
    unit = web_unit(_config_at(tmp_path / "config.toml"))

    assert _setting(unit, "AmbientCapabilities") == "CAP_NET_BIND_SERVICE"


@pytest.mark.parametrize("unit_for", [service_unit, web_unit])
def test_a_units_start_limit_is_in_the_section_systemd_reads_it_from(
    tmp_path: Path, unit_for: Callable[[Path], str]
) -> None:
    unit = unit_for(_config_at(tmp_path / "config.toml"))

    [unit_section, _] = unit.split("[Service]")
    assert "StartLimitIntervalSec=0" in unit_section


@pytest.mark.parametrize("unit_for", [service_unit, web_unit])
def test_only_a_wrong_config_keeps_a_unit_from_starting_again(
    tmp_path: Path, unit_for: Callable[[Path], str]
) -> None:
    unit = unit_for(_config_at(tmp_path / "config.toml"))

    assert _setting(unit, "Restart") == "always"
    assert _setting(unit, "RestartPreventExitStatus") == str(os.EX_CONFIG)


def test_the_unit_names_an_executable_by_absolute_path(tmp_path: Path) -> None:
    unit = service_unit(_config_at(tmp_path / "config.toml"))

    assert Path(_exec_start(unit)[0]).is_absolute()


def test_a_config_path_with_a_space_stays_one_argument(tmp_path: Path) -> None:
    config_path = _config_at(tmp_path / "my configs" / "config.toml")

    unit = service_unit(config_path)

    assert _exec_start(unit)[-1] == str(config_path)


def _exec_start(unit: str) -> list[str]:
    return shlex.split(_setting(unit, "ExecStart"))


def test_the_unit_runs_from_the_install_directory(tmp_path: Path) -> None:
    unit = service_unit(_config_at(tmp_path / "config.toml"))

    assert _setting(unit, "WorkingDirectory") == str(tmp_path)


def test_an_install_directory_with_a_space_is_left_unquoted(tmp_path: Path) -> None:
    install_dir = tmp_path / "my configs"

    unit = service_unit(_config_at(install_dir / "config.toml"))

    assert _setting(unit, "WorkingDirectory") == str(install_dir)


def _config_at(config_path: Path) -> Path:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("", encoding="utf-8")
    return config_path


def _setting(unit: str, name: str) -> str:
    [line] = [line for line in unit.splitlines() if line.startswith(f"{name}=")]
    return line.removeprefix(f"{name}=")


def test_no_unit_is_written_where_there_is_no_config(tmp_path: Path) -> None:
    with pytest.raises(NoInstall):
        service_unit(tmp_path / "config.toml")


def test_a_default_named_config_is_run_from_its_directory(tmp_path: Path) -> None:
    assert how_to_run(tmp_path / "config.toml") == f"cd {tmp_path} && now-spinning"


def test_a_config_named_otherwise_is_run_by_path(tmp_path: Path) -> None:
    config_path = tmp_path / "other.toml"

    assert how_to_run(config_path) == f"now-spinning --config {config_path}"


def test_a_default_named_config_in_a_directory_with_a_space_is_run_from_it(
    tmp_path: Path,
) -> None:
    install = tmp_path / "my install"

    command = shlex.split(how_to_run(install / "config.toml"))

    assert command == ["cd", str(install), "&&", "now-spinning"]


def test_a_config_path_with_a_space_is_run_as_one_argument(tmp_path: Path) -> None:
    config_path = tmp_path / "my install" / "other.toml"

    command = shlex.split(how_to_run(config_path))

    assert command == ["now-spinning", "--config", str(config_path)]
