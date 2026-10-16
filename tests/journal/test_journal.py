from __future__ import annotations

import dataclasses
import inspect
import json
import logging
import os
import threading
import time
import types
import typing
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from now_spinning import journal
from now_spinning.config import Config, Secrets
from now_spinning.journal import entries
from now_spinning.journal.writer import JournalFile, line


def test_every_kind_is_unique() -> None:
    kinds = [entry_type.kind for entry_type in all_entry_types()]
    assert len(kinds) == len(set(kinds))


def test_every_entry_renders_a_message_in_the_house_style() -> None:
    for entry_type in all_entry_types():
        message = build(entry_type).message()
        assert message, entry_type.__name__
        assert not message.endswith("."), entry_type.__name__
        assert message == message.strip(), entry_type.__name__
        assert "()" not in message, entry_type.__name__


def test_numbers_are_written_in_the_trailing_group() -> None:
    message = entries.IdentifyAccepted(
        release_id=1,
        artist="Sault",
        position="A1",
        title="Mama Bling",
        confidence=95.0,
        play_offset_ms=11380,
    ).message()
    assert message == (
        'Identified Sault — A1 "Mama Bling" (confidence=95.0, play_offset_ms=11380)'
    )


def test_empty_detail_leaves_no_dangling_parentheses() -> None:
    assert entries.IdentifyNotInCollection(
        artist="Sault", title="Wildfires"
    ).message() == ('Not in the collection: Sault — "Wildfires"')


def test_every_kind_parses_back_from_its_own_line() -> None:
    for entry_type in all_entry_types():
        entry = build(entry_type)
        written = json.loads(json.dumps(line(entry, seq=1, t=0.0), default=str))
        assert entries.parse(written) == entry, entry_type.__name__


def all_entry_types() -> list[type[entries.Entry]]:
    return [
        value
        for _, value in inspect.getmembers(entries, inspect.isclass)
        if issubclass(value, entries.Entry) and "kind" in vars(value)
    ]


def build(entry_type: type[entries.Entry]) -> entries.Entry:
    hints = typing.get_type_hints(entry_type)
    return entry_type(
        **{f.name: _sample(hints[f.name]) for f in dataclasses.fields(entry_type)}
    )


def _sample(annotation: Any) -> Any:
    if typing.get_origin(annotation) in (types.UnionType, typing.Union):
        annotation = next(
            arg for arg in typing.get_args(annotation) if arg is not type(None)
        )
    origin = typing.get_origin(annotation)
    if origin is tuple:
        return (_sample(typing.get_args(annotation)[0]),)
    if origin is list:
        return [_sample(typing.get_args(annotation)[0])]
    return {
        str: "x",
        int: 1,
        float: 1.0,
        entries.Elapsed: entries.Elapsed(1.0),
        bool: True,
        dict: {"x": "y"},
    }[origin or annotation]


def test_a_line_missing_a_field_with_a_default_takes_the_default() -> None:
    parsed = entries.parse(
        {"seq": 1, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-50.0]}
    )
    assert parsed == entries.Levels(block_ms=100, dbfs=(-50.0,), floor=None)


def test_a_key_the_kind_does_not_declare_is_ignored() -> None:
    parsed = entries.parse(
        {"seq": 1, "t": 0.0, "kind": "gap.held", "since_removed": True}
    )
    assert parsed == entries.GapHeld()


def test_a_line_missing_a_required_field_is_malformed() -> None:
    with pytest.raises(ValueError, match="block_ms"):
        entries.parse({"seq": 1, "t": 0.0, "kind": "levels", "dbfs": [-50.0]})


def test_a_kind_this_reader_predates_is_kept_as_read() -> None:
    raw = {"seq": 1, "t": 0.0, "kind": "future.kind", "field": 1}
    assert entries.parse(raw) == entries.Unknown(kind="future.kind", raw=raw)


def test_writes_one_line_per_entry_with_seq_and_t(tmp_path: Path) -> None:
    clock = iter([0.0, 0.5, 1.5, 4.25])
    journal_file = a_journal_file(tmp_path / "s.jsonl", clock=lambda: next(clock, 9.0))
    journal_file.write(entries.ProcessRunning(state="idle"))
    journal_file.write(entries.SourceExhausted())
    journal_file.close()

    raw_lines = body(tmp_path / "s.jsonl")
    assert [raw["seq"] for raw in raw_lines] == [2, 3]
    assert [raw["kind"] for raw in raw_lines] == ["process.running", "source.exhausted"]
    assert [raw["t"] for raw in raw_lines] == [1.5, 4.25]
    assert raw_lines[0]["state"] == "idle"


def test_the_log_line_is_the_entrys_own_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        entry = entries.CollectionLoaded(releases=61)
        journal_file.write(entry)
    assert caplog.messages == [entry.message()]
    journal_file.close()


def test_the_journal_is_not_filtered_by_log_level(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal_file.write(entries.GapHeld())
    journal_file.close()

    assert caplog.messages == []
    assert [raw["kind"] for raw in body(tmp_path / "s.jsonl")] == ["gap.held"]


def test_an_entry_below_the_terminal_level_is_journaled_without_its_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    messages: list[int] = []

    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal_file.write(_CountsMessages(messages=messages))
    journal_file.close()

    assert messages == []
    assert [raw["kind"] for raw in body(tmp_path / "s.jsonl")] == [
        "test.counts_messages"
    ]


@dataclasses.dataclass(frozen=True)
class _CountsMessages(entries.Entry):
    kind = "test.counts_messages"
    log_level = logging.DEBUG
    messages: list[int]

    def message(self) -> str:
        self.messages.append(1)
        return "Counts messages"


def test_an_unconfigured_journal_logs_without_a_file(
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal.configure()
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal.write(entries.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]
    assert journal.path() is None


def test_elapsed_converts_a_monotonic_reading(tmp_path: Path) -> None:
    clock = iter([100.0])
    journal_file = a_journal_file(tmp_path / "s.jsonl", clock=lambda: next(clock, 0.0))
    assert journal_file.elapsed(112.5) == 12.5
    journal_file.close()


def test_non_json_values_are_encoded(tmp_path: Path) -> None:
    from pathlib import Path

    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.write(entries.WavStarted(path=str(Path("a/b.wav"))))
    journal_file.write(entries.Levels(block_ms=100, dbfs=(-52.3, -51.0), floor=None))
    journal_file.close()

    raw_lines = body(tmp_path / "s.jsonl")
    assert raw_lines[0]["path"] == "a/b.wav"
    assert raw_lines[1]["dbfs"] == [-52.3, -51.0]
    assert "floor" not in raw_lines[1]
    assert raw_lines[1].get("floor") is None


def test_held_entries_reach_the_file_only_on_commit(tmp_path: Path) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.hold()
    journal_file.write(entries.GapHeld())
    assert body(tmp_path / "s.jsonl") == []

    journal_file.commit()
    journal_file.write(entries.SourceExhausted())
    journal_file.close()
    assert [raw["kind"] for raw in body(tmp_path / "s.jsonl")] == [
        "gap.held",
        "source.exhausted",
    ]


def test_a_snapshot_is_what_a_commit_would_write_and_leaves_the_hold(
    tmp_path: Path,
) -> None:
    path = tmp_path / "s.jsonl"
    journal_file = a_journal_file(path)
    journal_file.write(entries.ProcessRunning(state="idle"))
    journal_file.hold()
    journal_file.write(entries.GapHeld())

    snapshot = journal_file.snapshot()

    assert [raw["kind"] for raw in body(path)] == ["process.running"]
    journal_file.commit()
    journal_file.close()
    assert snapshot is not None
    assert snapshot.path == path
    assert snapshot.lines == tuple(path.read_text().splitlines())


def test_a_snapshot_drops_a_held_write_once_the_file_already_took(
    tmp_path: Path,
) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.hold()
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.write_once(2, entries.SourceExhausted())

    snapshot = journal_file.snapshot()

    assert snapshot is not None
    assert [json.loads(line)["kind"] for line in snapshot.lines] == [
        "process.started",
        "process.running",
        "source.exhausted",
    ]


def test_a_rotate_that_cannot_open_its_file_leaves_no_file_open(
    tmp_path: Path,
) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    not_a_directory = tmp_path / "f"
    not_a_directory.write_text("")

    with pytest.raises(OSError):
        journal_file.rotate(not_a_directory / "t.jsonl", first_entry=HEADER)

    journal_file.write(entries.SourceExhausted())
    journal_file.close()
    assert journal_file.path is None
    assert journal_file.snapshot() is None


def test_a_journal_with_no_file_has_no_snapshot() -> None:
    assert JournalFile().snapshot() is None


def test_rotating_brackets_the_held_entries(tmp_path: Path) -> None:
    journal_file = a_journal_file(tmp_path / "one.jsonl")
    journal_file.write(entries.ProcessRunning(state="idle"))
    journal_file.hold()
    journal_file.write(entries.GapHeld())
    journal_file.rotate(
        tmp_path / "two.jsonl",
        last_entry=entries.JournalSplit(path="two.jsonl", reason="different_record"),
        first_entry=entries.ProcessRunning(state="playing"),
    )
    journal_file.close()

    assert [raw["kind"] for raw in body(tmp_path / "one.jsonl")] == [
        "process.running",
        "journal.split",
    ]
    second_raw_lines = read(tmp_path / "two.jsonl")
    assert [raw["kind"] for raw in second_raw_lines] == ["process.running", "gap.held"]
    assert [raw["seq"] for raw in second_raw_lines] == [1, 2]
    assert second_raw_lines[0]["t"] >= body(tmp_path / "one.jsonl")[-1]["t"]


def test_closing_writes_out_what_is_still_held(tmp_path: Path) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.hold()
    journal_file.write(entries.GapHeld())
    journal_file.close()
    assert [raw["kind"] for raw in body(tmp_path / "s.jsonl")] == ["gap.held"]


def test_renaming_carries_the_open_file(tmp_path: Path) -> None:
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.write(entries.ProcessRunning(state="idle"))
    journal_file.rename(tmp_path / "s-marbled.jsonl")
    journal_file.write(entries.SourceExhausted())
    assert journal_file.path == tmp_path / "s-marbled.jsonl"
    journal_file.close()

    assert not (tmp_path / "s.jsonl").exists()
    assert len(body(tmp_path / "s-marbled.jsonl")) == 2


def test_a_journal_with_no_files_holds_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal.configure()
    journal.playback_began()
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal.write(entries.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]


def test_write_once_writes_again_in_the_next_file(tmp_path: Path) -> None:
    journal_file = a_journal_file(tmp_path / "one.jsonl")
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.write_once(2, entries.SourceExhausted())
    assert [raw["kind"] for raw in body(tmp_path / "one.jsonl")] == [
        "process.running",
        "source.exhausted",
    ]

    journal_file.rotate(tmp_path / "two.jsonl", first_entry=HEADER)
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.close()
    assert [raw["kind"] for raw in body(tmp_path / "two.jsonl")] == ["process.running"]


def test_a_held_write_once_is_not_taken_twice_by_the_file_it_lands_in(
    tmp_path: Path,
) -> None:
    journal_file = a_journal_file(tmp_path / "one.jsonl")
    journal_file.hold()
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.rotate(tmp_path / "two.jsonl", first_entry=HEADER)
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.close()

    assert [raw["kind"] for raw in body(tmp_path / "two.jsonl")] == ["process.running"]


def test_a_held_write_once_the_file_left_already_took_lands_in_the_next_file(
    tmp_path: Path,
) -> None:
    journal_file = a_journal_file(tmp_path / "one.jsonl")
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.hold()
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))

    journal_file.rotate(tmp_path / "two.jsonl", first_entry=HEADER)

    journal_file.close()
    assert [raw["kind"] for raw in body(tmp_path / "two.jsonl")] == ["process.running"]


def test_a_held_write_once_committed_to_the_file_that_took_it_is_dropped(
    tmp_path: Path,
) -> None:
    journal_file = a_journal_file(tmp_path / "one.jsonl")
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))
    journal_file.hold()
    journal_file.write_once(1, entries.ProcessRunning(state="idle"))

    journal_file.commit()

    journal_file.close()
    assert [raw["kind"] for raw in body(tmp_path / "one.jsonl")] == ["process.running"]


def test_rotating_puts_the_file_left_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = tmp_path / "one.jsonl"
    journal_file = JournalFile(sync_every_s=3600)
    journal_file.rotate(left, first_entry=HEADER)
    journal_file.write(entries.ProcessRunning(state="idle"))
    left_synced = threading.Event()

    def fsync(descriptor: int) -> None:
        if os.fstat(descriptor).st_ino == left.stat().st_ino:
            left_synced.set()

    monkeypatch.setattr(os, "fsync", fsync)

    journal_file.rotate(tmp_path / "two.jsonl", first_entry=HEADER)

    assert left_synced.wait(timeout=5)
    journal_file.close()


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def body(path: Path) -> list[dict[str, Any]]:
    """The lines after the header."""
    return read(path)[1:]


def test_secrets_never_reach_the_journal(tmp_path: Path) -> None:
    config = Config(
        secrets=Secrets(
            acr_access_key="ACRKEY-shouldnotappear",
            acr_access_secret="ACRSECRET-shouldnotappear",
            discogs_token="DISCOGS-shouldnotappear",
        )
    )
    journal_file = a_journal_file(tmp_path / "s.jsonl")
    journal_file.write(
        entries.ProcessStarted(
            version="0.1.0",
            started_at="2026-07-28T00:00:00+00:00",
            config=config.dump(),
        )
    )
    journal_file.close()

    text = (tmp_path / "s.jsonl").read_text()
    assert "shouldnotappear" not in text
    assert "secrets" not in text
    assert (
        body(tmp_path / "s.jsonl")[0]["config"]["turntable"]["min_music_dbfs"] == -44.0
    )


HEADER = entries.ProcessStarted(
    version="0.1.0", started_at="2026-07-28T00:00:00+00:00", config={}
)


def a_journal_file(
    path: Path, *, clock: Callable[[], float] = time.monotonic
) -> JournalFile:
    journal_file = JournalFile(clock=clock)
    journal_file.rotate(path, first_entry=HEADER)
    return journal_file


def test_every_field_on_the_time_base_is_known_by_name() -> None:
    assert {"t", "clip_start_t", "clip_end_t", "started_t"} <= entries.time_base_keys()
    assert "ended_t" in entries.time_base_keys()  # optional, so typed Elapsed | None
    assert "duration_ms" not in entries.time_base_keys()
