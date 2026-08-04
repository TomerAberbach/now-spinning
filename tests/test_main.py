"""The subcommands that run instead of a session, and the startup checks."""

import logging
import os
import time
from pathlib import Path

import pytest

from now_spinning.__main__ import main
from now_spinning.service import warn_if_clock_is_unset

A_YEAR_S = 365 * 24 * 3600


def config_written_at(tmp_path: Path, when: float):
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    os.utime(path, (when, when))
    return str(path)


def test_a_clock_predating_the_config_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = config_written_at(tmp_path, time.time() + A_YEAR_S)

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(config)

    assert "clock" in caplog.text


def test_a_plausible_clock_says_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = config_written_at(tmp_path, time.time() - A_YEAR_S)

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(config)

    assert caplog.text == ""


def test_a_unit_is_refused_for_a_config_that_is_not_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main(["service-unit", "--config", str(tmp_path / "config.toml")])

    assert status == 1
    assert capsys.readouterr().out == ""


def test_a_unit_is_printed_for_a_config_that_is_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")

    status = main(["service-unit", "--config", str(config)])

    assert status == 0
    assert "ExecStart=" in capsys.readouterr().out


def test_a_missing_config_is_left_to_the_config_loader(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(str(tmp_path / "absent.toml"))

    assert caplog.text == ""
