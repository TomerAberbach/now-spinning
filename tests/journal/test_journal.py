from __future__ import annotations

import dataclasses
import inspect
import json
import logging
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


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def a_journal(
    path: Path, *, clock: Callable[[], float] = time.monotonic
) -> JournalFile:
    written = JournalFile(clock=clock)
    written.rotate(path)
    return written


def all_entry_types() -> list[type[entries.Entry]]:
    return [
        value
        for _, value in inspect.getmembers(entries, inspect.isclass)
        if issubclass(value, entries.Entry) and "kind" in vars(value)
    ]


def _sample(annotation: Any) -> Any:
    if isinstance(annotation, types.UnionType):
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


def build(entry_type: type[entries.Entry]) -> entries.Entry:
    hints = typing.get_type_hints(entry_type)
    return entry_type(
        **{f.name: _sample(hints[f.name]) for f in dataclasses.fields(entry_type)}
    )


def test_every_kind_is_unique() -> None:
    kinds = [t.kind for t in all_entry_types()]
    assert len(kinds) == len(set(kinds))


def test_every_entry_renders_a_message_in_the_house_style() -> None:
    for entry_type in all_entry_types():
        message = build(entry_type).message()
        assert message, entry_type.__name__
        assert not message.endswith("."), entry_type.__name__
        assert message == message.strip(), entry_type.__name__
        assert "()" not in message, entry_type.__name__


def test_numbers_are_rendered_in_the_trailing_group() -> None:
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
    assert entries.IdentifyNoCollectionMatch(
        artist="Sault", title="Wildfires"
    ).message() == ('No collection match: Sault — "Wildfires"')


def test_every_kind_parses_back_from_its_own_line() -> None:
    for entry_type in all_entry_types():
        entry = build(entry_type)
        written = json.loads(json.dumps(line(entry, seq=1, t=0.0), default=str))
        assert entries.parse(written) == entry, entry_type.__name__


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
    clock = iter([0.0, 1.5, 4.25])
    written = a_journal(tmp_path / "s.jsonl", clock=lambda: next(clock, 9.0))
    written.write(entries.ProcessRunning(state="idle"))
    written.write(entries.SourceExhausted())
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert [entry["seq"] for entry in lines] == [1, 2]
    assert [entry["kind"] for entry in lines] == ["process.running", "source.exhausted"]
    assert [entry["t"] for entry in lines] == [1.5, 4.25]
    assert lines[0]["state"] == "idle"


def test_the_log_line_is_the_entrys_own_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        entry = entries.CollectionLoaded(releases=61)
        written.write(entry)
    assert caplog.messages == [entry.message()]
    written.close()


def test_the_journal_is_not_filtered_by_log_level(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        written.write(entries.GapHeld())
    written.close()

    assert caplog.messages == []
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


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
    written = a_journal(tmp_path / "s.jsonl", clock=lambda: next(clock, 0.0))
    assert written.elapsed(112.5) == 12.5
    written.close()


def test_non_json_values_are_encoded(tmp_path: Path) -> None:
    from pathlib import Path

    written = a_journal(tmp_path / "s.jsonl")
    written.write(entries.WavStarted(path=str(Path("a/b.wav"))))
    written.write(entries.Levels(block_ms=100, dbfs=(-52.3, -51.0), floor=None))
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert lines[0]["path"] == "a/b.wav"
    assert lines[1]["dbfs"] == [-52.3, -51.0]
    assert "floor" not in lines[1]
    assert lines[1].get("floor") is None


def test_held_entries_reach_the_file_only_on_commit(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.hold()
    written.write(entries.GapHeld())
    assert read(tmp_path / "s.jsonl") == []

    written.commit()
    written.write(entries.SourceExhausted())
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == [
        "gap.held",
        "source.exhausted",
    ]


def test_rotating_brackets_the_held_entries(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "one.jsonl")
    written.write(entries.ProcessRunning(state="idle"))
    written.hold()
    written.write(entries.GapHeld())
    written.rotate(
        tmp_path / "two.jsonl",
        last=entries.JournalSplit(path="two.jsonl", reason="different_record"),
        first=entries.ProcessRunning(state="playing"),
    )
    written.close()

    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "process.running",
        "journal.split",
    ]
    two = read(tmp_path / "two.jsonl")
    assert [entry["kind"] for entry in two] == ["process.running", "gap.held"]
    assert [entry["seq"] for entry in two] == [1, 2]
    assert two[0]["t"] >= read(tmp_path / "one.jsonl")[-1]["t"]


def test_closing_writes_out_what_is_still_held(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.hold()
    written.write(entries.GapHeld())
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


def test_renaming_carries_the_open_file(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.write(entries.ProcessRunning(state="idle"))
    written.rename(tmp_path / "s-marbled.jsonl")
    written.write(entries.SourceExhausted())
    written.close()

    assert not (tmp_path / "s.jsonl").exists()
    assert written.path == tmp_path / "s-marbled.jsonl"
    assert len(read(tmp_path / "s-marbled.jsonl")) == 2


def test_a_journal_with_no_files_holds_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal.configure()
    journal.playback_began()
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal.write(entries.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]


def test_write_once_writes_again_in_the_next_file(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "one.jsonl")
    written.write_once(1, entries.ProcessRunning(state="idle"))
    written.write_once(1, entries.ProcessRunning(state="idle"))
    written.write_once(2, entries.SourceExhausted())
    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "process.running",
        "source.exhausted",
    ]

    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, entries.ProcessRunning(state="idle"))
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "two.jsonl")] == [
        "process.running"
    ]


def test_a_held_write_once_is_not_taken_twice_by_the_file_it_lands_in(
    tmp_path: Path,
) -> None:
    written = a_journal(tmp_path / "one.jsonl")
    written.hold()
    written.write_once(1, entries.ProcessRunning(state="idle"))
    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, entries.ProcessRunning(state="idle"))
    written.close()

    assert [entry["kind"] for entry in read(tmp_path / "two.jsonl")] == [
        "process.running"
    ]


def test_secrets_never_reach_the_journal(tmp_path: Path) -> None:
    config = Config(
        secrets=Secrets(
            acr_access_key="ACRKEY-shouldnotappear",
            acr_access_secret="ACRSECRET-shouldnotappear",
            discogs_token="DISCOGS-shouldnotappear",
        )
    )
    written = a_journal(tmp_path / "s.jsonl")
    written.write(
        entries.ProcessStarted(
            version="0.1.0",
            started_at="2026-07-28T00:00:00+00:00",
            config=config.snapshot(),
        )
    )
    written.close()

    body = (tmp_path / "s.jsonl").read_text()
    assert "shouldnotappear" not in body
    assert "secrets" not in body
    assert json.loads(body)["config"]["turntable"]["min_music_dbfs"] == -44.0


def test_every_field_on_the_time_base_is_known_by_name() -> None:
    assert {"t", "clip_start_t", "clip_end_t", "started_t"} <= entries.time_base_keys()
    assert "duration_ms" not in entries.time_base_keys()
