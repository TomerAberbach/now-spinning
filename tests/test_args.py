import pytest

from now_spinning.args import (
    Command,
    LiveRun,
    Record,
    ReplayRun,
    Run,
    Snapshot,
    parse_args,
)


def test_defaults_are_a_live_run() -> None:
    args = parse_args([])

    assert args == Run(LiveRun(), config_path="config.toml", verbose=False)


def test_flags_parse_into_a_replay() -> None:
    args = parse_args(["-c", "other.toml", "--replay", "side-a.wav", "--loop", "-v"])

    assert args == Run(
        ReplayRun("side-a.wav", loop=True), config_path="other.toml", verbose=True
    )


def test_a_subcommand_keeps_the_default_config() -> None:
    args = parse_args(["init"])

    assert args == Command("init", config_path="config.toml")


def test_a_subcommand_takes_a_config_of_its_own() -> None:
    args = parse_args(["service-unit", "-c", "/etc/now-spinning/config.toml"])

    assert args == Command("service-unit", config_path="/etc/now-spinning/config.toml")


def test_a_config_before_the_subcommand_stands() -> None:
    args = parse_args(["-c", "/etc/now-spinning/config.toml", "init"])

    assert args == Command("init", config_path="/etc/now-spinning/config.toml")


def test_loop_applies_to_replay_only(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--loop"])

    assert "--loop only applies to --replay" in capsys.readouterr().err


@pytest.mark.parametrize(
    "flags",
    [
        ["--replay", "side-a.wav"],
        ["--loop"],
    ],
)
def test_a_run_flag_is_refused_beside_a_subcommand(flags: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args([*flags, "init"])


def test_record_takes_seconds_and_a_config() -> None:
    args = parse_args(["record", "300", "-c", "other/config.toml"])

    assert args == Record(300.0, config_path="other/config.toml")


def test_record_refuses_a_run_flag() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--replay", "side-a.wav", "record", "300"])


def test_snapshot_takes_a_journal_name_and_a_config() -> None:
    args = parse_args(["snapshot", "20261010-034540.jsonl", "-c", "other/config.toml"])

    assert args == Snapshot("20261010-034540.jsonl", config_path="other/config.toml")


def test_snapshot_takes_no_journal_name_too() -> None:
    assert parse_args(["snapshot"]) == Snapshot()


def test_verbose_is_taken_by_a_subcommand() -> None:
    args = parse_args(["-v", "init"])

    assert args == Command("init", verbose=True)


def test_the_durations_report_is_a_subcommand() -> None:
    args = parse_args(["durations-report", "-c", "other/config.toml"])

    assert args == Command("durations-report", config_path="other/config.toml")


def test_verbose_is_taken_after_a_subcommand_too() -> None:
    args = parse_args(["init", "-v"])

    assert args == Command("init", verbose=True)
