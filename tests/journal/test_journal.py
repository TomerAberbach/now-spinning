"""The journal: what lands in the file, and what the terminal shows."""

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
from now_spinning.journal.example import Example
from now_spinning.journal.writer import Journal


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def a_journal(path: Path, *, clock: Callable[[], float] = time.monotonic) -> Journal:
    """A journal writing straight to ``path``, with nothing segmenting it."""
    written = Journal(clock=clock)
    written.rotate(path)
    return written


def all_entry_types() -> list[type[entries.Entry]]:
    """Every kind a journal can hold; the bases that declare none are not kinds."""
    return [
        value
        for _, value in inspect.getmembers(entries, inspect.isclass)
        if issubclass(value, entries.Entry) and "kind" in vars(value)
    ]


def _sample(annotation: Any) -> Any:
    """A plausible value for one field, from its type annotation."""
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


# -- the schema ---------------------------------------------------------------


def test_every_kind_is_unique() -> None:
    kinds = [t.kind for t in all_entry_types()]
    assert len(kinds) == len(set(kinds))


def test_every_entry_renders_a_message_in_the_house_style() -> None:
    """Sentence case, no trailing period: see docs/journal.md."""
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


# -- writing ------------------------------------------------------------------


def test_writes_one_line_per_entry_with_seq_and_t(tmp_path: Path) -> None:
    clock = iter([0.0, 1.5, 4.25])
    written = a_journal(tmp_path / "s.jsonl", clock=lambda: next(clock, 9.0))
    written.write(entries.SessionRunning(state="idle"))
    written.write(entries.SourceExhausted())
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert [entry["seq"] for entry in lines] == [1, 2]
    assert [entry["kind"] for entry in lines] == ["session.running", "source.exhausted"]
    # t is measured from the journal's origin, the clock's first reading.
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
    """``-v`` decides what the terminal shows, never what is journaled."""
    written = a_journal(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        written.write(entries.GapHeld())  # a debug-level entry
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
    written.write(entries.RecordingStarted(path=str(Path("a/b.wav"))))
    written.write(entries.Levels(block_ms=100, dbfs=(-52.3, -51.0), floor=None))
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert lines[0]["path"] == "a/b.wav"
    assert lines[1]["dbfs"] == [-52.3, -51.0]
    # A None field is left out rather than written as a null; readers reach
    # it through .get either way.
    assert "floor" not in lines[1]
    assert lines[1].get("floor") is None


# -- holding and rotating -----------------------------------------------------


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
    written.write(entries.SessionRunning(state="idle"))
    written.hold()
    written.write(entries.GapHeld())
    written.rotate(
        tmp_path / "two.jsonl",
        last=entries.JournalSplit(path="two.jsonl", reason="different_record"),
        first=entries.SessionRunning(state="playing"),
    )
    written.close()

    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "session.running",
        "journal.split",
    ]
    # The new file opens with its header, then the entries held for it.
    two = read(tmp_path / "two.jsonl")
    assert [entry["kind"] for entry in two] == ["session.running", "gap.held"]
    # seq restarts per file; t keeps counting from the process's own origin.
    assert [entry["seq"] for entry in two] == [1, 2]
    assert two[0]["t"] >= read(tmp_path / "one.jsonl")[-1]["t"]


def test_closing_writes_out_what_is_still_held(tmp_path: Path) -> None:
    """A shutdown mid-hold is not a reason to drop the entries."""
    written = a_journal(tmp_path / "s.jsonl")
    written.hold()
    written.write(entries.GapHeld())
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


def test_renaming_carries_the_open_file(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.write(entries.SessionRunning(state="idle"))
    written.rename(tmp_path / "s-marbled.jsonl")
    written.write(entries.SourceExhausted())
    written.close()

    assert not (tmp_path / "s.jsonl").exists()
    assert written.path == tmp_path / "s-marbled.jsonl"
    assert len(read(tmp_path / "s-marbled.jsonl")) == 2


def test_a_journal_with_no_files_holds_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With no file there is nothing to decide, so a needle drop must not
    swallow the entries that follow it."""
    journal.configure()
    journal.playback_began(0.0)
    with caplog.at_level(logging.INFO, logger="now_spinning"):
        journal.write(entries.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]


def test_write_once_writes_again_in_the_next_file(tmp_path: Path) -> None:
    """A new file holds nothing of what earlier ones did, so it takes the
    entry it already has upstream again."""
    written = a_journal(tmp_path / "one.jsonl")
    written.write_once(1, entries.SessionRunning(state="idle"))
    written.write_once(1, entries.SessionRunning(state="idle"))
    written.write_once(2, entries.SourceExhausted())
    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "session.running",
        "source.exhausted",
    ]

    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, entries.SessionRunning(state="idle"))
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "two.jsonl")] == [
        "session.running"
    ]


def test_a_held_write_once_is_not_taken_twice_by_the_file_it_lands_in(
    tmp_path: Path,
) -> None:
    """An entry parked by a hold carries its key into whichever file it ends
    up in, so that file doesn't take the same entry a second time."""
    written = a_journal(tmp_path / "one.jsonl")
    written.hold()
    written.write_once(1, entries.SessionRunning(state="idle"))
    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, entries.SessionRunning(state="idle"))
    written.close()

    assert [entry["kind"] for entry in read(tmp_path / "two.jsonl")] == [
        "session.running"
    ]


# -- secrets ------------------------------------------------------------------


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
        entries.SessionStarted(
            version="0.1.0",
            started_at="2026-07-28T00:00:00+00:00",
            config=config.snapshot(),
        )
    )
    written.close()

    body = (tmp_path / "s.jsonl").read_text()
    assert "shouldnotappear" not in body
    assert "secrets" not in body
    # The settings that shape detection are there, which is the point.
    assert json.loads(body)["config"]["turntable"]["min_music_dbfs"] == -44.0


# -- fixtures -----------------------------------------------------------------


def an_example(**overrides: Any) -> Example:
    from now_spinning.collection.release import Release, Track
    from now_spinning.journal.example import TruthIdentification

    return Example(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(
                Track("A1", "Mama Bling", 221_000),
                Track("A2", "Dogs", None),
            ),
        ),
        block_ms=100,
        levels=[-52.3, -51.0, -83.1] * 7,
        track_starts=[(1.5, "A1"), (2.0, "A2")],
        anchors={"A1": "fingerprint", "A2": "manual"},
        identifications=[
            (
                2.1,
                TruthIdentification(position="A2", duration_ms=228_000, confidence=61),
            )
        ],
        **overrides,
    )


def test_an_example_round_trips(tmp_path: Path) -> None:
    from now_spinning.journal import example

    original = an_example()
    example.write(tmp_path / "data.jsonl", original)
    back = example.load(tmp_path / "data.jsonl")

    assert back.release == original.release
    assert back.levels == original.levels
    assert back.track_starts == original.track_starts
    assert back.anchors == original.anchors
    assert back.identifications == original.identifications


def test_an_example_is_a_journal(tmp_path: Path) -> None:
    """Same reserved keys and entry kinds as a session's own journal."""
    from now_spinning.journal import example

    example.write(tmp_path / "data.jsonl", an_example())
    lines = read(tmp_path / "data.jsonl")

    assert all({"seq", "t", "kind"} <= line.keys() for line in lines)
    assert [line["seq"] for line in lines] == list(range(1, len(lines) + 1))
    assert [line["t"] for line in lines] == sorted(line["t"] for line in lines)
    assert {line["kind"] for line in lines} == {
        "collection.release",
        "truth.identification",
        "truth.track_start",
        "levels",
    }


def test_a_header_is_carried_through_verbatim(tmp_path: Path) -> None:
    from now_spinning.journal import example

    header = [{"seq": 99, "t": 0.0, "kind": "session.started", "version": "0.1.0"}]
    example.write(tmp_path / "data.jsonl", an_example(), header=header)

    first = read(tmp_path / "data.jsonl")[0]
    assert first["kind"] == "session.started"
    assert first["version"] == "0.1.0"
    assert first["seq"] == 1  # renumbered into the file's own sequence


def test_loading_an_example_without_a_release_is_an_error(tmp_path: Path) -> None:
    from now_spinning.journal import example

    (tmp_path / "data.jsonl").write_text(
        '{"seq": 1, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-50.0]}\n'
    )
    with pytest.raises(ValueError, match="no collection.release"):
        example.load(tmp_path / "data.jsonl")


def test_a_coarse_level_entry_expands_to_the_traces_own_resolution(
    tmp_path: Path,
) -> None:
    """Idle is traced at one level a second, playing at one a block."""
    from now_spinning.journal import example

    (tmp_path / "data.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "seq": 1,
                        "t": 0.0,
                        "kind": "collection.release",
                        "discogs_id": 1,
                        "title": "Marbled",
                        "artist": "Abhi the Nomad",
                        "tracklist": [
                            {
                                "position": "A1",
                                "side": "A",
                                "index": 1,
                                "title": "Mama Bling",
                                "duration_ms": 221_000,
                            }
                        ],
                    }
                ),
                json.dumps(
                    {
                        "seq": 2,
                        "t": 1.0,
                        "kind": "levels",
                        "block_ms": 1000,
                        "dbfs": [-83.0],
                    }
                ),
                json.dumps(
                    {
                        "seq": 3,
                        "t": 2.0,
                        "kind": "levels",
                        "block_ms": 100,
                        "dbfs": [-52.0, -51.0],
                    }
                ),
            ]
        )
        + "\n"
    )

    loaded = example.load(tmp_path / "data.jsonl")
    assert loaded.block_ms == 100
    assert loaded.levels == [-83.0] * 10 + [-52.0, -51.0]


def test_a_truncated_final_line_is_skipped(tmp_path: Path) -> None:
    """A session killed mid-write still has a journal worth reading."""
    from now_spinning.journal import example

    example.write(tmp_path / "data.jsonl", an_example())
    body = (tmp_path / "data.jsonl").read_text()
    (tmp_path / "data.jsonl").write_text(body + '{"seq": 99, "t": 1.0, "ki')

    assert example.load(tmp_path / "data.jsonl").release.discogs_id == 1


def test_every_field_on_the_time_base_is_known_by_name() -> None:
    """A reader laying a journal onto another origin shifts these, so a new
    Elapsed field must be found by its type rather than remembered."""
    assert {"t", "clip_start_t", "clip_end_t", "started_t"} <= entries.time_base_keys()
    assert "duration_ms" not in entries.time_base_keys()
