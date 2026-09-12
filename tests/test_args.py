import pytest

from now_spinning.args import parse_args


def test_defaults_come_from_the_dataclass() -> None:
    args = parse_args([])
    assert args.command is None
    assert args.config == "config.toml"
    assert args.file is None
    assert not args.loop
    assert not args.record
    assert not args.verbose


def test_flags_parse() -> None:
    args = parse_args(["-c", "other.toml", "--file", "side-a.wav", "--loop", "-v"])
    assert args.config == "other.toml"
    assert args.file == "side-a.wav"
    assert args.loop
    assert args.verbose


def test_a_subcommand_keeps_the_default_config() -> None:
    args = parse_args(["init"])

    assert args.command == "init"
    assert args.config == "config.toml"


def test_a_subcommand_takes_a_config_of_its_own() -> None:
    args = parse_args(["service-unit", "-c", "/etc/now-spinning/config.toml"])

    assert args.command == "service-unit"
    assert args.config == "/etc/now-spinning/config.toml"


def test_a_config_before_the_subcommand_stands() -> None:
    args = parse_args(["-c", "/etc/now-spinning/config.toml", "init"])

    assert args.command == "init"
    assert args.config == "/etc/now-spinning/config.toml"


def test_record_applies_to_live_capture_only() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--file", "side-a.wav", "--record", "out.wav"])


@pytest.mark.parametrize(
    "flags",
    [
        ["--file", "side-a.wav"],
        ["--record", "out.wav"],
    ],
)
def test_a_session_flag_is_refused_beside_a_subcommand(flags: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args([*flags, "init"])


def test_verbose_is_taken_by_a_subcommand() -> None:
    args = parse_args(["-v", "init"])

    assert args.command == "init"
    assert args.verbose


def test_the_durations_report_is_a_subcommand() -> None:
    args = parse_args(["durations-report", "-c", "other/config.toml"])

    assert args.command == "durations-report"
    assert args.config == "other/config.toml"
