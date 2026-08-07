"""What an install is made of: a config directory, and a service unit for it.

An install from an index has no checkout to copy a starting config out of, so
the templates ship in the package and ``init`` writes them where the user asked
for them. Nothing here is part of a session: these run instead of one, from
``__main__``.
"""

from __future__ import annotations

import getpass
import shlex
import shutil
import sys
from pathlib import Path

_TEMPLATE_DIR = Path(__file__).parent / "templates"


def write_starting_files(config_path: Path) -> list[Path]:
    """Write the starting ``config.toml`` and ``.env`` at ``config_path``.

    Returns the files it wrote. An existing file is kept, because the settings
    someone edited are worth more than the ones shipped. It stays out of the
    return, so a caller can name the files it made.
    """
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
    """The systemd unit for the install ``config_path`` belongs to.

    The executable is this process's own console script rather than a name on
    ``PATH``, since a tool installed into a virtualenv is on that virtualenv's
    ``PATH`` alone, and systemd starts with a ``PATH`` of its own.

    The paths in ``ExecStart`` are quoted, because systemd splits that line on
    whitespace and an install directory may contain a space. ``WorkingDirectory``
    is not, because systemd takes the rest of that line as one path and would
    read the quotes as part of it.
    """
    template = (_TEMPLATE_DIR / "now-spinning.service").read_text(encoding="utf-8")
    resolved = config_path.resolve()
    return (
        template.replace("@USER@", getpass.getuser())
        .replace("@EXECUTABLE@", _console_script())
        .replace("@WORKDIR@", str(resolved.parent))
        .replace("@CONFIG@", shlex.quote(str(resolved)))
    )


def _console_script() -> str:
    """The absolute path of the ``now-spinning`` command being run.

    ``sys.argv[0]`` is what the shell resolved, which is the console script
    itself unless the package was run as ``python -m now_spinning``. That form
    has no console script to name, so the unit gets the interpreter and the
    module instead.
    """
    invoked = Path(sys.argv[0]).resolve()
    if invoked.name in ("__main__.py", "now_spinning"):
        return f"{shlex.quote(sys.executable)} -m now_spinning"
    return shlex.quote(str(invoked))
