from __future__ import annotations

import getpass
import shlex
import shutil
import sys
from pathlib import Path

_TEMPLATE_DIR = Path(__file__).parent / "templates"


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
    template = (_TEMPLATE_DIR / "now-spinning.service").read_text(encoding="utf-8")
    resolved = config_path.resolve()
    # systemd splits ExecStart on whitespace but takes the rest of a
    # WorkingDirectory line as one path, quotes included.
    return (
        template.replace("@USER@", getpass.getuser())
        .replace("@EXECUTABLE@", _console_script())
        .replace("@WORKDIR@", str(resolved.parent))
        .replace("@CONFIG@", shlex.quote(str(resolved)))
    )


def _console_script() -> str:
    # systemd starts with a PATH of its own, so the unit needs the absolute
    # path of the console script.
    invoked = Path(sys.argv[0]).resolve()
    if invoked.name in ("__main__.py", "now_spinning"):
        return f"{shlex.quote(sys.executable)} -m now_spinning"
    return shlex.quote(str(invoked))
