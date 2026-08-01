import pytest

from record_keeper.args import parse_args


def test_defaults_come_from_the_dataclass() -> None:
    args = parse_args([])
    assert args.config == "config.toml"
    assert args.file is None
    assert not args.loop
    assert not args.record
    assert not args.durations_report
    assert not args.verbose


def test_flags_parse() -> None:
    args = parse_args(["-c", "other.toml", "--file", "side-a.wav", "--loop", "-v"])
    assert args.config == "other.toml"
    assert args.file == "side-a.wav"
    assert args.loop
    assert args.verbose


def test_record_applies_to_live_capture_only() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--file", "side-a.wav", "--record", "out.wav"])
