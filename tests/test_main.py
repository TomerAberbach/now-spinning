"""Startup checks in the CLI entry point."""

import logging
import os
import time
from pathlib import Path

import pytest

from record_keeper.__main__ import _warn_if_clock_is_unset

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

    with caplog.at_level(logging.WARNING, logger="record_keeper"):
        _warn_if_clock_is_unset(config)

    assert "clock" in caplog.text


def test_a_plausible_clock_says_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = config_written_at(tmp_path, time.time() - A_YEAR_S)

    with caplog.at_level(logging.WARNING, logger="record_keeper"):
        _warn_if_clock_is_unset(config)

    assert caplog.text == ""


def test_a_missing_config_is_left_to_the_config_loader(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="record_keeper"):
        _warn_if_clock_is_unset(str(tmp_path / "absent.toml"))

    assert caplog.text == ""
