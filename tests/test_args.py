from pathlib import Path

import pytest

from now_spinning import __version__
from now_spinning.args import (
    BackUp,
    DurationsReport,
    Init,
    LiveRun,
    NextScreen,
    PanelPattern,
    PanelTest,
    QueueScreen,
    Record,
    Renew,
    ReplayRun,
    Restore,
    Run,
    ServiceUnit,
    SetScreen,
    Snapshot,
    UnqueueScreen,
    Watch,
    Web,
    WebUnit,
    parse_args,
)
from now_spinning.idle_slot import IdleSlot
from now_spinning.renewal import Renewable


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

    assert args == Init(config_path="config.toml")


def test_a_subcommand_takes_a_config_of_its_own() -> None:
    args = parse_args(["service-unit", "-c", "/etc/now-spinning/config.toml"])

    assert args == ServiceUnit(config_path="/etc/now-spinning/config.toml")


def test_a_config_before_the_subcommand_stands() -> None:
    args = parse_args(["-c", "/etc/now-spinning/config.toml", "init"])

    assert args == Init(config_path="/etc/now-spinning/config.toml")


def test_version_prints_the_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        parse_args(["--version"])

    assert exited.value.code == 0
    assert capsys.readouterr().out.strip() == __version__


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


def test_verbose_is_taken_by_the_durations_report() -> None:
    args = parse_args(["-v", "durations-report"])

    assert args == DurationsReport(verbose=True)


def test_the_durations_report_is_a_subcommand() -> None:
    args = parse_args(["durations-report", "-c", "other/config.toml"])

    assert args == DurationsReport(config_path="other/config.toml")


def test_renew_takes_a_cache_and_a_config() -> None:
    args = parse_args(["renew", "works", "-c", "other/config.toml"])

    assert args == Renew(Renewable.WORKS, "other/config.toml")


def test_watch_takes_a_config() -> None:
    args = parse_args(["watch", "-c", "other/config.toml"])

    assert args == Watch(config_path="other/config.toml")


def test_next_screen_takes_a_config() -> None:
    args = parse_args(["next-screen", "-c", "other/config.toml"])

    assert args == NextScreen(config_path="other/config.toml")


def test_set_screen_takes_an_idle_screen_and_a_config() -> None:
    args = parse_args(["set-screen", "origins", "-c", "other/config.toml"])

    assert args == SetScreen(IdleSlot.ORIGINS, config_path="other/config.toml")


def test_queue_screen_takes_an_idle_screen_and_a_config() -> None:
    args = parse_args(["queue-screen", "origins", "-c", "other/config.toml"])

    assert args == QueueScreen(IdleSlot.ORIGINS, config_path="other/config.toml")


def test_unqueue_screen_takes_a_config() -> None:
    args = parse_args(["unqueue-screen", "-c", "other/config.toml"])

    assert args == UnqueueScreen(config_path="other/config.toml")


@pytest.mark.parametrize(
    ("given", "destination"),
    [
        ([], Path()),
        (["/mnt/usb"], Path("/mnt/usb")),
        (["-"], None),
    ],
    ids=["the current directory", "a path", "stdout"],
)
def test_backup_takes_where_to_write(
    given: list[str], destination: Path | None
) -> None:
    args = parse_args(["backup", *given, "-c", "other/config.toml"])

    assert args == BackUp(destination, config_path="other/config.toml")


def test_restore_takes_a_backup_and_a_config() -> None:
    args = parse_args(["restore", "b.tar.gz", "-c", "other/config.toml"])

    assert args == Restore(Path("b.tar.gz"), config_path="other/config.toml")


@pytest.mark.parametrize(
    ("flags", "pattern"),
    [
        ([], PanelPattern.FRAME),
        (["--bar"], PanelPattern.BAR),
        (["--gray"], PanelPattern.GRAYS),
        (["--clear"], PanelPattern.CLEAR),
    ],
)
def test_test_panel_takes_what_to_paint(
    flags: list[str], pattern: PanelPattern
) -> None:
    args = parse_args(["test-panel", *flags, "--driver", "epd7in5_V2"])

    assert args == PanelTest(pattern, driver="epd7in5_V2")


def test_test_panel_paints_one_thing() -> None:
    with pytest.raises(SystemExit):
        parse_args(["test-panel", "--gray", "--clear"])


def test_set_screen_refuses_a_name_no_idle_screen_has() -> None:
    with pytest.raises(SystemExit):
        parse_args(["set-screen", "card"])


def test_verbose_is_taken_after_the_durations_report_too() -> None:
    args = parse_args(["durations-report", "-v"])

    assert args == DurationsReport(verbose=True)


@pytest.mark.parametrize(
    "subcommand",
    [
        "init",
        "service-unit",
        "record",
        "snapshot",
        "next-screen",
        "set-screen",
        "queue-screen",
        "unqueue-screen",
        "renew",
        "watch",
    ],
)
@pytest.mark.parametrize("position", ["before", "after"])
def test_verbose_is_refused_where_nothing_logs(subcommand: str, position: str) -> None:
    arguments = [subcommand, *_POSITIONALS.get(subcommand, [])]
    with pytest.raises(SystemExit):
        parse_args(["-v", *arguments] if position == "before" else [*arguments, "-v"])


_POSITIONALS = {
    "record": ["60"],
    "set-screen": ["origins"],
    "queue-screen": ["origins"],
    "renew": ["works"],
}
"""What a subcommand takes before its flags."""


def test_web_parses() -> None:
    assert parse_args(["web"]) == Web(config_path="config.toml")


def test_web_unit_parses() -> None:
    assert parse_args(["-c", "other.toml", "web-unit"]) == WebUnit("other.toml")
