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

from record_keeper import journal
from record_keeper.config import Config, Secrets
from record_keeper.journal import records
from record_keeper.journal.fixture import Fixture
from record_keeper.journal.writer import Journal


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def a_journal(path: Path, *, clock: Callable[[], float] = time.monotonic) -> Journal:
    """A journal writing straight to ``path``, with nothing segmenting it."""
    written = Journal(clock=clock)
    written.rotate(path)
    return written


def all_record_types() -> list[type[records.Record]]:
    return [
        value
        for _, value in inspect.getmembers(records, inspect.isclass)
        if issubclass(value, records.Record) and value is not records.Record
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
    return {
        str: "x",
        int: 1,
        float: 1.0,
        bool: True,
        dict: {"x": "y"},
    }[origin or annotation]


def build(record_type: type[records.Record]) -> records.Record:
    hints = typing.get_type_hints(record_type)
    return record_type(
        **{f.name: _sample(hints[f.name]) for f in dataclasses.fields(record_type)}
    )


# -- the schema ---------------------------------------------------------------


def test_every_kind_is_unique() -> None:
    kinds = [t.kind for t in all_record_types()]
    assert len(kinds) == len(set(kinds))


def test_every_record_renders() -> None:
    for record_type in all_record_types():
        assert build(record_type).message()


def test_messages_follow_the_house_style() -> None:
    """Sentence case, no trailing period: see docs/journal.md."""
    for record_type in all_record_types():
        message = build(record_type).message()
        assert not message.endswith("."), record_type.__name__
        assert message == message.strip(), record_type.__name__
        assert "()" not in message, record_type.__name__


def test_numbers_are_rendered_in_the_trailing_group() -> None:
    message = records.IdentifyAccepted(
        release_id=1,
        artist="Sault",
        position="A1",
        title="Mama Bling",
        score=95.0,
        play_offset_ms=11380,
    ).message()
    assert message == (
        'Identified Sault — A1 "Mama Bling" (score=95.0, play_offset_ms=11380)'
    )


def test_empty_detail_leaves_no_dangling_parentheses() -> None:
    assert records.IdentifyNoCollectionMatch(
        artist="Sault", title="Wildfires"
    ).message() == ('No collection match: Sault — "Wildfires"')


# -- writing ------------------------------------------------------------------


def test_writes_one_line_per_record_with_seq_and_t(tmp_path: Path) -> None:
    clock = iter([0.0, 1.5, 4.25])
    written = a_journal(tmp_path / "s.jsonl", clock=lambda: next(clock, 9.0))
    written.write(records.SessionRunning(state="idle"))
    written.write(records.SourceExhausted())
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert [entry["seq"] for entry in lines] == [1, 2]
    assert [entry["kind"] for entry in lines] == ["session.running", "source.exhausted"]
    # t is measured from the journal's epoch, the clock's first reading.
    assert [entry["t"] for entry in lines] == [1.5, 4.25]
    assert lines[0]["state"] == "idle"


def test_the_log_line_is_the_records_own_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        record = records.CollectionLoaded(releases=61)
        written.write(record)
    assert caplog.messages == [record.message()]
    written.close()


def test_the_journal_is_not_filtered_by_log_level(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """``-v`` decides what the terminal shows, never what is journaled."""
    written = a_journal(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        written.write(records.GapHeld())  # a debug-level record
    written.close()

    assert caplog.messages == []
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


def test_an_unconfigured_journal_logs_without_a_file(
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal.configure()
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        journal.write(records.SourceExhausted())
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
    written.write(records.RecordingStarted(path=str(Path("a/b.wav"))))
    written.write(records.Levels(block_ms=100, dbfs=(-52.3, -51.0), floor=None))
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert lines[0]["path"] == "a/b.wav"
    assert lines[1]["dbfs"] == [-52.3, -51.0]
    # A None field is left out rather than written as a null; readers reach
    # it through .get either way.
    assert "floor" not in lines[1]
    assert lines[1].get("floor") is None


# -- holding and rotating -----------------------------------------------------


def test_held_records_reach_the_file_only_on_commit(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.hold()
    written.write(records.GapHeld())
    assert read(tmp_path / "s.jsonl") == []

    written.commit()
    written.write(records.SourceExhausted())
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == [
        "gap.held",
        "source.exhausted",
    ]


def test_rotating_brackets_the_held_records(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "one.jsonl")
    written.write(records.SessionRunning(state="idle"))
    written.hold()
    written.write(records.GapHeld())
    written.rotate(
        tmp_path / "two.jsonl",
        last=records.JournalSplit(path="two.jsonl", reason="different_record"),
        first=records.SessionRunning(state="playing"),
    )
    written.close()

    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "session.running",
        "journal.split",
    ]
    # The new file opens with its header, then the records held for it.
    two = read(tmp_path / "two.jsonl")
    assert [entry["kind"] for entry in two] == ["session.running", "gap.held"]
    # seq restarts per file; t keeps counting from the run's own epoch.
    assert [entry["seq"] for entry in two] == [1, 2]
    assert two[0]["t"] >= read(tmp_path / "one.jsonl")[-1]["t"]


def test_closing_writes_out_what_is_still_held(tmp_path: Path) -> None:
    """A shutdown mid-hold is not a reason to drop the records."""
    written = a_journal(tmp_path / "s.jsonl")
    written.hold()
    written.write(records.GapHeld())
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


def test_renaming_carries_the_open_file(tmp_path: Path) -> None:
    written = a_journal(tmp_path / "s.jsonl")
    written.write(records.SessionRunning(state="idle"))
    written.rename(tmp_path / "s-marbled.jsonl")
    written.write(records.SourceExhausted())
    written.close()

    assert not (tmp_path / "s.jsonl").exists()
    assert written.path == tmp_path / "s-marbled.jsonl"
    assert len(read(tmp_path / "s-marbled.jsonl")) == 2


def test_a_journal_with_no_files_holds_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With no file there is nothing to decide, so a needle drop must not
    swallow the records that follow it."""
    journal.configure()
    journal.playback_began(0.0)
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        journal.write(records.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]


def test_write_once_writes_again_in_the_next_file(tmp_path: Path) -> None:
    """A new file holds nothing of what earlier ones did, so it takes the
    record it already has upstream again."""
    written = a_journal(tmp_path / "one.jsonl")
    written.write_once(1, records.SessionRunning(state="idle"))
    written.write_once(1, records.SessionRunning(state="idle"))
    written.write_once(2, records.SourceExhausted())
    assert [entry["kind"] for entry in read(tmp_path / "one.jsonl")] == [
        "session.running",
        "source.exhausted",
    ]

    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, records.SessionRunning(state="idle"))
    written.close()
    assert [entry["kind"] for entry in read(tmp_path / "two.jsonl")] == [
        "session.running"
    ]


def test_a_held_write_once_is_not_taken_twice_by_the_file_it_lands_in(
    tmp_path: Path,
) -> None:
    """A record parked by a hold carries its key into whichever file it ends
    up in, so that file doesn't take the same record a second time."""
    written = a_journal(tmp_path / "one.jsonl")
    written.hold()
    written.write_once(1, records.SessionRunning(state="idle"))
    written.rotate(tmp_path / "two.jsonl")
    written.write_once(1, records.SessionRunning(state="idle"))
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
        records.SessionStarted(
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
    assert json.loads(body)["config"]["turntable"]["music_threshold_dbfs"] == -44.0


# -- fixtures -----------------------------------------------------------------


def a_fixture(**overrides: Any) -> Fixture:
    from record_keeper.catalog.release import Release, Track
    from record_keeper.journal.fixture import TruthIdentification

    return Fixture(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(
                Track("A1", 1, "Mama Bling", 221_000),
                Track("A2", 2, "Dogs", None),
            ),
        ),
        block_ms=100,
        levels=[-52.3, -51.0, -83.1] * 7,
        track_starts=[(1.5, "A1"), (2.0, "A2")],
        anchors={"A1": "fingerprint", "A2": "manual"},
        identifications=[
            (2.1, TruthIdentification(position="A2", duration_ms=228_000, score=61))
        ],
        **overrides,
    )


def test_a_fixture_round_trips(tmp_path: Path) -> None:
    from record_keeper.journal import fixture

    original = a_fixture()
    fixture.write(tmp_path / "data.jsonl", original)
    back = fixture.load(tmp_path / "data.jsonl")

    assert back.release == original.release
    assert back.levels == original.levels
    assert back.track_starts == original.track_starts
    assert back.anchors == original.anchors
    assert back.identifications == original.identifications


def test_a_fixture_is_a_journal(tmp_path: Path) -> None:
    """Same reserved keys and record kinds as a session's own journal."""
    from record_keeper.journal import fixture

    fixture.write(tmp_path / "data.jsonl", a_fixture())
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
    from record_keeper.journal import fixture

    header = [{"seq": 99, "t": 0.0, "kind": "session.started", "version": "0.1.0"}]
    fixture.write(tmp_path / "data.jsonl", a_fixture(), header=header)

    first = read(tmp_path / "data.jsonl")[0]
    assert first["kind"] == "session.started"
    assert first["version"] == "0.1.0"
    assert first["seq"] == 1  # renumbered into the file's own sequence


def test_loading_a_fixture_without_a_release_is_an_error(tmp_path: Path) -> None:
    from record_keeper.journal import fixture

    (tmp_path / "data.jsonl").write_text(
        '{"seq": 1, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-50.0]}\n'
    )
    with pytest.raises(ValueError, match="no collection.release"):
        fixture.load(tmp_path / "data.jsonl")


def test_a_coarse_level_record_expands_to_the_traces_own_resolution(
    tmp_path: Path,
) -> None:
    """Idle is traced at one level a second, playing at one a block."""
    from record_keeper.journal import fixture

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

    loaded = fixture.load(tmp_path / "data.jsonl")
    assert loaded.block_ms == 100
    assert loaded.levels == [-83.0] * 10 + [-52.0, -51.0]


def test_a_truncated_final_line_is_skipped(tmp_path: Path) -> None:
    """A session killed mid-write still has a journal worth reading."""
    from record_keeper.journal import fixture

    fixture.write(tmp_path / "data.jsonl", a_fixture())
    body = (tmp_path / "data.jsonl").read_text()
    (tmp_path / "data.jsonl").write_text(body + '{"seq": 99, "t": 1.0, "ki')

    assert fixture.load(tmp_path / "data.jsonl").release.discogs_id == 1
