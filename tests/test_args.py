import pytest

from now_spinning.args import Command, Live, Replay, Session, parse_args


def test_defaults_are_a_live_session() -> None:
    args = parse_args([])

    assert args == Session(Live(record=None), config="config.toml", verbose=False)


def test_flags_parse_into_a_replay() -> None:
    args = parse_args(["-c", "other.toml", "--file", "side-a.wav", "--loop", "-v"])

    assert args == Session(
        Replay("side-a.wav", loop=True), config="other.toml", verbose=True
    )


def test_record_parses_into_live_capture() -> None:
    args = parse_args(["--record", "out.wav"])

    assert args == Session(Live(record="out.wav"))


def test_a_subcommand_keeps_the_default_config() -> None:
    args = parse_args(["init"])

    assert args == Command("init", config="config.toml")


def test_a_subcommand_takes_a_config_of_its_own() -> None:
    args = parse_args(["service-unit", "-c", "/etc/now-spinning/config.toml"])

    assert args == Command("service-unit", config="/etc/now-spinning/config.toml")


def test_a_config_before_the_subcommand_stands() -> None:
    args = parse_args(["-c", "/etc/now-spinning/config.toml", "init"])

    assert args == Command("init", config="/etc/now-spinning/config.toml")


def test_record_applies_to_live_capture_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--file", "side-a.wav", "--record", "out.wav"])

    assert "--record only applies to live capture" in capsys.readouterr().err


def test_loop_applies_to_replay_only(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--loop"])

    assert "--loop only applies to --file replay" in capsys.readouterr().err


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

    assert args == Command("init", verbose=True)


def test_the_durations_report_is_a_subcommand() -> None:
    args = parse_args(["durations-report", "-c", "other/config.toml"])

    assert args == Command("durations-report", config="other/config.toml")
