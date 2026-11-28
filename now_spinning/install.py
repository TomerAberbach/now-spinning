from __future__ import annotations

import getpass
import shlex
import shutil
import sys
from pathlib import Path

from .config import DEFAULT_CONFIG_NAME


def write_starting_files(config_path: Path) -> list[Path]:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for template, destination in (
        ("config.toml", config_path),
        ("env", config_path.parent / ".env"),
    ):
        if destination.exists():
            continue
        shutil.copyfile(_TEMPLATE_DIR / template, destination)
        written.append(destination)
    return written


def service_unit(config_path: Path) -> str:
    return _unit("now-spinning.service", config_path)


def web_unit(config_path: Path) -> str:
    return _unit("now-spinning-web.service", config_path)


def _unit(name: str, config_path: Path) -> str:
    if not config_path.exists():
        raise NoInstall(config_path)
    template = (_TEMPLATE_DIR / name).read_text(encoding="utf-8")
    resolved = config_path.resolve()
    # systemd splits ExecStart on whitespace but takes the rest of a
    # WorkingDirectory line as one path, quotes included.
    return (
        template.replace("@USER@", getpass.getuser())
        .replace("@EXECUTABLE@", _console_script())
        .replace("@WORKDIR@", str(resolved.parent))
        .replace("@CONFIG@", shlex.quote(str(resolved)))
    )


_TEMPLATE_DIR = Path(__file__).parent / "templates"


class NoInstall(Exception):
    """No config at the path, so there is no install to write a unit for."""

    def __init__(self, config_path: Path) -> None:
        super().__init__(f"No config at {config_path.resolve()}")
        self.config_path = config_path


def _console_script() -> str:
    # systemd starts with a PATH of its own, so the unit needs the absolute
    # path of the console script.
    invoked = Path(sys.argv[0]).resolve()
    if invoked.name in ("__main__.py", "now_spinning"):
        return f"{shlex.quote(sys.executable)} -m now_spinning"
    return shlex.quote(str(invoked))


def how_to_run(config_path: Path) -> str:
    """The command that runs the install at ``config_path``."""
    if config_path.name != DEFAULT_CONFIG_NAME:
        return f"now-spinning --config {shlex.quote(str(config_path))}"
    return f"cd {shlex.quote(str(config_path.parent))} && now-spinning"
