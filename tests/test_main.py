import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning import journal
from now_spinning.__main__ import main
from now_spinning.audio.recorder import Recorder
from now_spinning.backup import unpacked
from now_spinning.collection.cache import JsonReleaseCache
from now_spinning.collection.discogs import DiscogsSource
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.live import LiveCollection
from now_spinning.config import AudioConfig, DiscogsConfig, load_config
from now_spinning.control import ControlServer
from now_spinning.live_state import LiveObserver
from now_spinning.process import Process
from now_spinning.service import warn_if_clock_is_unset
from now_spinning.thread import to_thread
from tests.collection.fakes import FakeReleaseSource, fetched
from tests.fakes import no_renewals


def test_a_clock_predating_the_config_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config_path = config_written_at(tmp_path, time.time() + A_YEAR_S)

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(config_path)

    assert "clock" in caplog.text


def test_a_plausible_clock_says_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config_path = config_written_at(tmp_path, time.time() - A_YEAR_S)

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(config_path)

    assert caplog.text == ""


def config_written_at(tmp_path: Path, when: float):
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    os.utime(path, (when, when))
    return str(path)


A_YEAR_S = 365 * 24 * 3600


def test_a_panel_that_does_not_open_fails_its_test(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")

    status = main(
        ["test-panel", "--driver", "no_such_driver", "--config", str(config_path)]
    )

    assert status == 1
    assert "no_such_driver" in capsys.readouterr().err


def test_a_unit_is_refused_for_a_config_that_is_not_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main(["service-unit", "--config", str(tmp_path / "config.toml")])

    assert status == 1
    assert capsys.readouterr().out == ""


def test_a_unit_is_printed_for_a_config_that_is_there(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")

    status = main(["service-unit", "--config", str(config_path)])

    assert status == 0
    assert "ExecStart=" in capsys.readouterr().out


def test_a_missing_config_is_left_to_the_config_loader(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        warn_if_clock_is_unset(str(tmp_path / "absent.toml"))

    assert caplog.text == ""


def test_a_replay_that_runs_out_stops_cleanly(tmp_path: Path) -> None:
    config_path = an_install(tmp_path)

    status = main(["--replay", str(tmp_path / "side-a.wav"), "-c", str(config_path)])

    assert status == 0
    assert stopped_reason(tmp_path)["reason"] == "stopped"


def test_a_crash_is_journaled_as_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = an_install(tmp_path)

    async def crash(self: Process, *, heartbeat: object = None) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(Process, "run", crash)

    with pytest.raises(RuntimeError):
        main(["--replay", str(tmp_path / "side-a.wav"), "-c", str(config_path)])

    stopped = stopped_reason(tmp_path)
    assert stopped["reason"] == "crashed"
    assert "RuntimeError" in stopped["error"]


def test_a_job_left_hung_does_not_keep_the_process_from_exiting(
    tmp_path: Path,
) -> None:
    config_path = an_install(tmp_path)
    program = """
import asyncio, atexit, sys, time
from now_spinning.__main__ import main
from now_spinning.audio.source import AudioStalledError
from now_spinning.process import Process
from now_spinning.thread import to_thread

async def stall(self, *, heartbeat=None):
    hung = asyncio.create_task(to_thread(time.sleep, 60))
    await asyncio.sleep(0.1)
    hung.cancel()
    raise AudioStalledError("no audio from the device")

Process.run = stall
atexit.register(time.sleep, 60)
sys.exit(main(sys.argv[1:]))
"""

    exited = subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            "--replay",
            tmp_path / "side-a.wav",
            "-c",
            config_path,
        ],
        timeout=30,
        check=False,
    )

    assert exited.returncode == 1
    assert stopped_reason(tmp_path)["reason"] == "audio_stalled"


def test_a_crash_while_starting_is_journaled_as_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = an_install(tmp_path)

    async def crash(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("now_spinning.__main__.build_collection", crash)

    with pytest.raises(RuntimeError):
        main(["--replay", str(tmp_path / "side-a.wav"), "-c", str(config_path)])

    stopped = stopped_reason(tmp_path)
    assert stopped["reason"] == "crashed"
    assert "RuntimeError" in stopped["error"]


def test_a_full_fetch_asked_for_while_starting_reaches_the_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = an_install(tmp_path)
    collection = RequestCountingCollection(tmp_path)

    async def build_after_a_sighup(
        *args: object, **kwargs: object
    ) -> tuple[LiveCollection, DiscogsSource]:
        os.kill(os.getpid(), signal.SIGHUP)
        await asyncio.sleep(0.1)
        return collection, DiscogsSource(DiscogsConfig(), "")

    monkeypatch.setattr("now_spinning.__main__.build_collection", build_after_a_sighup)

    status = main(["--replay", str(tmp_path / "side-a.wav"), "-c", str(config_path)])

    assert status == 0
    assert collection.full_fetches == 1


class RequestCountingCollection(LiveCollection):
    def __init__(self, cache_dir: Path) -> None:
        super().__init__(
            fetched(),
            source=FakeReleaseSource(),
            release_cache=JsonReleaseCache(cache_dir / "discogs.json", []),
            duration_cache=DurationCache(cache_dir / "durations.json"),
            config=DiscogsConfig(),
        )
        self.full_fetches = 0

    def request_full_fetch(self) -> None:
        self.full_fetches += 1


def test_record_with_no_process_running_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install(tmp_path)

    status = main(["record", "60", "-c", str(config_path)])

    assert status == 1
    assert "Is the service running?" in capsys.readouterr().err


async def test_snapshot_prints_the_open_journal_only_under_the_name_asked_for(
    short_tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install(short_tmp_path)
    journal.start(
        short_tmp_path / "journals",
        datetime(2026, 1, 1, tzinfo=UTC),
        keep=2,
        version="test",
        config={},
    )
    journal_path = journal.path()
    assert journal_path is not None
    control_socket = load_config(config_path).control_socket

    async with ControlServer(
        control_socket,
        Recorder(AudioConfig(sample_rate=8000, channels=1)),
        LiveObserver(),
        no_renewals(),
    ):
        other_status = await to_thread(
            lambda: main(["snapshot", "other.jsonl", "-c", str(config_path)])
        )
        other_output = capsys.readouterr()
        status = await to_thread(
            lambda: main(["snapshot", journal_path.name, "-c", str(config_path)])
        )

    assert other_status == 1
    assert other_output.out == ""
    assert f"The open journal is {journal_path.name}" in other_output.err
    assert status == 0
    assert capsys.readouterr().out.splitlines() == journal_path.read_text().splitlines()


def test_snapshot_cut_off_mid_reply_says_the_connection_broke(
    short_tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install(short_tmp_path)
    control_socket = load_config(config_path).control_socket
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listening:
        listening.bind(str(control_socket))
        listening.listen()
        hang_up = threading.Thread(target=lambda: hung_up_unanswered(listening))
        hang_up.start()
        status = main(["snapshot", "-c", str(config_path)])
        hang_up.join()

    assert status == 1
    assert "The connection to the process broke" in capsys.readouterr().err


def test_a_request_the_process_has_no_meaning_for_reports_its_reply(
    short_tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install(short_tmp_path)
    control_socket = load_config(config_path).control_socket
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listening:
        listening.bind(str(control_socket))
        listening.listen()
        answering = threading.Thread(target=lambda: answered_as_malformed(listening))
        answering.start()
        status = main(["next-screen", "-c", str(config_path)])
        answering.join()

    assert status == 1
    assert "did not understand the request: send a record" in capsys.readouterr().err


def answered_as_malformed(listening: socket.socket) -> None:
    connection, _ = listening.accept()
    with connection:
        connection.recv(1024)
        connection.sendall(b'{"malformed": "send a record"}\n')


def hung_up_unanswered(listening: socket.socket) -> None:
    """Takes part of the request and hangs up on the rest, which Linux reports
    to the client as a reset connection."""
    connection, _ = listening.accept()
    with connection:
        connection.recv(1)


def an_install(tmp_path: Path) -> Path:
    """A config, a fresh collection cache and a short WAV, so a replay runs
    with no device and no network."""
    (tmp_path / "config.toml").write_text(
        "[journal]\nenabled = true\n", encoding="utf-8"
    )
    (tmp_path / ".env").write_text(
        "ACRCLOUD_ACCESS_KEY=key\nACRCLOUD_ACCESS_SECRET=secret\n", encoding="utf-8"
    )
    release_cache = JsonReleaseCache(tmp_path / "cache/discogs.json", [])
    release_cache.save(fetched())
    with wave.open(str(tmp_path / "side-a.wav"), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8_000)
        wav.writeframes(bytes(2 * 800))
    return tmp_path / "config.toml"


def test_a_missing_key_is_refused_in_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install(tmp_path)
    (tmp_path / ".env").write_text("ACRCLOUD_ACCESS_KEY=\n", encoding="utf-8")

    status = main(["--config", str(config_path)])

    assert status == os.EX_CONFIG
    assert capsys.readouterr().err.endswith(
        "A key is wrong: set ACRCLOUD_ACCESS_KEY and ACRCLOUD_ACCESS_SECRET in .env\n"
    )


def stopped_reason(tmp_path: Path) -> dict[str, Any]:
    (journal_path,) = (tmp_path / "journals").glob("*.jsonl")
    last = json.loads(journal_path.read_text().splitlines()[-1])
    assert last["kind"] == "process.stopped"
    return last


def test_web_is_refused_while_it_is_off(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")

    status = main(["-c", str(config_path), "web"])

    assert status == os.EX_CONFIG
    assert "[web] is off" in capsys.readouterr().err


@pytest.mark.parametrize(
    "command",
    [
        [],
        ["web"],
        ["durations-report"],
        ["record", "60"],
        ["snapshot"],
        ["watch"],
        ["renew", "works"],
        ["next-screen"],
        ["set-screen", "origins"],
        ["queue-screen", "origins"],
        ["unqueue-screen"],
    ],
)
@pytest.mark.parametrize(
    ("contents", "fault"),
    [
        ("[web\n", "Expected ']'"),
        ("[web]\nport = 0\n", "web.port: Input should be"),
        ("[facts]\nenabled = true\n", "Value error, [facts] needs"),
    ],
    ids=["not TOML", "out of bounds", "inconsistent"],
)
def test_a_wrong_config_is_reported_in_one_line_and_not_worth_starting_again(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    contents: str,
    fault: str,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(contents, encoding="utf-8")

    status = main(["-c", str(config_path), *command])

    assert status == os.EX_CONFIG
    [line] = capsys.readouterr().err.splitlines()
    assert line.startswith(f"The config is wrong: {fault}")


@pytest.mark.parametrize("command", [[], ["web"], ["next-screen"]])
def test_a_missing_config_is_reported_in_one_line_and_worth_starting_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    status = main(["-c", str(tmp_path / "config.toml"), *command])

    assert status == 1
    [line] = capsys.readouterr().err.splitlines()
    assert line.startswith("Config file not found")


def test_a_backup_written_to_a_directory_restores_on_another_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install_with_history(tmp_path / "old")
    other_config_path = tmp_path / "new" / "config.toml"
    main(["init", "-c", str(other_config_path)])
    backups = tmp_path / "backups"
    backups.mkdir()

    backup_status = main(["backup", str(backups), "-c", str(config_path)])
    (backup_path,) = backups.iterdir()
    restore_status = main(["restore", str(backup_path), "-c", str(other_config_path)])

    assert (backup_status, restore_status) == (0, 0)
    assert (tmp_path / "new/history/2026-08.jsonl").read_text() == "{}\n"
    assert "1 month of history" in capsys.readouterr().out


def test_a_backup_to_stdout_prints_only_the_backup(
    tmp_path: Path, capfdbinary: pytest.CaptureFixture[bytes]
) -> None:
    config_path = an_install_with_history(tmp_path)

    status = main(["backup", "-", "-c", str(config_path)])

    assert status == 0
    assert list(unpacked(capfdbinary.readouterr().out).months) == ["2026-08.jsonl"]


def test_a_backup_of_nothing_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("", encoding="utf-8")

    status = main(["backup", str(tmp_path / "b.tar.gz"), "-c", str(config_path)])

    assert status == 1
    assert "Nothing to back up" in capsys.readouterr().err
    assert not (tmp_path / "b.tar.gz").exists()


@pytest.mark.parametrize("name", ["usb", "usb/b.tar.gz"])
def test_a_backup_to_a_drive_that_is_not_there_is_refused(
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install_with_history(tmp_path)

    status = main(["backup", str(tmp_path / name), "-c", str(config_path)])

    assert status == 1
    assert str(tmp_path / name) in capsys.readouterr().err
    assert not (tmp_path / "usb").exists()


async def test_a_restore_is_refused_while_the_service_runs(
    short_tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install_with_history(short_tmp_path)

    async with ControlServer(
        load_config(config_path).control_socket,
        Recorder(AudioConfig(sample_rate=8000, channels=1)),
        LiveObserver(),
        no_renewals(),
    ):
        status = await to_thread(
            lambda: main(["restore", "b.tar.gz", "-c", str(config_path)])
        )

    assert status == 1
    assert "stop the service first" in capsys.readouterr().err


def test_a_restore_names_the_history_it_would_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_path = an_install_with_history(tmp_path)
    backup_path = tmp_path / "b.tar.gz"
    main(["backup", str(backup_path), "-c", str(config_path)])
    month_path = tmp_path / "history/2026-08.jsonl"
    month_path.write_text("{}\n{}\n", encoding="utf-8")

    status = main(["restore", str(backup_path), "-c", str(config_path)])

    assert status == 1
    assert str(month_path) in capsys.readouterr().err
    assert month_path.read_text() == "{}\n{}\n"


def an_install_with_history(directory: Path) -> Path:
    (directory / "history").mkdir(parents=True)
    (directory / "history/2026-08.jsonl").write_text("{}\n", encoding="utf-8")
    config_path = directory / "config.toml"
    config_path.write_text("[history]\nenabled = true\n", encoding="utf-8")
    return config_path
