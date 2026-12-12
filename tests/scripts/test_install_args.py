import subprocess
import sys
from pathlib import Path

import pytest

from tests.paths import REPO_ROOT


@pytest.mark.parametrize(
    "flags", [["--config", "config.toml"], []], ids=["named", "found"]
)
def test_a_wrong_config_is_reported_in_one_line(
    tmp_path: Path, flags: list[str]
) -> None:
    (tmp_path / "config.toml").write_text("[jounal]\n", encoding="utf-8")

    refind = refind_run_in(tmp_path, flags)

    assert refind.returncode == 1
    [line] = refind.stderr.splitlines()
    assert line.startswith("The config can't be used: jounal: ")


def test_a_config_that_cannot_be_read_is_reported_in_one_line(tmp_path: Path) -> None:
    (tmp_path / "config.toml").mkdir()

    refind = refind_run_in(tmp_path, [])

    assert refind.returncode == 1
    [line] = refind.stderr.splitlines()
    assert line.startswith("The config can't be used: ")


def refind_run_in(
    directory: Path, flags: list[str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            REPO_ROOT / "scripts" / "debug" / "refind.py",
            "journal.jsonl",
            *flags,
        ],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )
