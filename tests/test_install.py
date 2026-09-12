import shlex
import tomllib
from pathlib import Path

from now_spinning.config import Config, load_config
from now_spinning.install import service_unit, write_starting_files

_RECOMMENDATIONS = {"audio.device", "webhook.url"}


def test_the_starting_files_are_written_where_the_config_was_asked_for(
    tmp_path: Path,
) -> None:
    written_paths = write_starting_files(tmp_path / "install" / "config.toml")

    assert written_paths == [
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

    written_paths = write_starting_files(path)

    assert written_paths == [tmp_path / ".env"]
    assert load_config(path).journal.dir == tmp_path / "mine"


def test_the_starting_config_repeats_the_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    write_starting_files(path)
    template = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = Config().snapshot()

    drifted = {
        f"{section}.{name}": (value, defaults[section][name])
        for section, settings in template.items()
        for name, value in settings.items()
        if name != "enabled"
        and f"{section}.{name}" not in _RECOMMENDATIONS
        and value != defaults[section][name]
    }

    assert drifted == {}


def test_the_unit_names_the_config_it_was_given(tmp_path: Path) -> None:
    unit = service_unit(tmp_path / "config.toml")

    assert f"--config {tmp_path / 'config.toml'}" in unit
    assert "@" not in unit


def test_the_unit_names_an_executable_by_absolute_path(tmp_path: Path) -> None:
    unit = service_unit(tmp_path / "config.toml")

    assert Path(_exec_start(unit)[0]).is_absolute()


def test_a_config_path_with_a_space_stays_one_argument(tmp_path: Path) -> None:
    config_path = tmp_path / "my configs" / "config.toml"

    unit = service_unit(config_path)

    assert _exec_start(unit)[-1] == str(config_path)


def test_the_unit_runs_from_the_install_directory(tmp_path: Path) -> None:
    unit = service_unit(tmp_path / "config.toml")

    assert _setting(unit, "WorkingDirectory") == str(tmp_path)


def test_an_install_directory_with_a_space_is_left_unquoted(tmp_path: Path) -> None:
    install_dir = tmp_path / "my configs"

    unit = service_unit(install_dir / "config.toml")

    assert _setting(unit, "WorkingDirectory") == str(install_dir)


def _exec_start(unit: str) -> list[str]:
    return shlex.split(_setting(unit, "ExecStart"))


def _setting(unit: str, name: str) -> str:
    [line] = [line for line in unit.splitlines() if line.startswith(f"{name}=")]
    return line.removeprefix(f"{name}=")
