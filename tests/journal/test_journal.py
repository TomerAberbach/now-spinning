"""The journal: what lands in the file, and what the terminal shows."""

from __future__ import annotations

import dataclasses
import inspect
import json
import logging
import types
import typing

import pytest

from record_keeper import journal
from record_keeper.config import Config, Secrets
from record_keeper.journal import records


def read(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def all_record_types() -> list[type[records.Record]]:
    return [
        value
        for _, value in inspect.getmembers(records, inspect.isclass)
        if issubclass(value, records.Record) and value is not records.Record
    ]


def _sample(annotation):
    """A plausible value for one field, from its type annotation."""
    if isinstance(annotation, types.UnionType):
        annotation = next(
            arg for arg in typing.get_args(annotation) if arg is not type(None)
        )
    if typing.get_origin(annotation) is tuple:
        return (_sample(typing.get_args(annotation)[0]),)
    return {
        str: "x",
        int: 1,
        float: 1.0,
        bool: True,
        # Shaped like a now_playing snapshot, the one dict a message reads into.
        dict: {"track_position": "A1", "track_title": "Mama Bling"},
    }[annotation]


def build(record_type: type[records.Record]) -> records.Record:
    hints = typing.get_type_hints(record_type)
    return record_type(
        **{f.name: _sample(hints[f.name]) for f in dataclasses.fields(record_type)}
    )


# -- the schema ---------------------------------------------------------------


def test_every_kind_is_unique():
    kinds = [t.kind for t in all_record_types()]
    assert len(kinds) == len(set(kinds))


def test_every_record_renders():
    for record_type in all_record_types():
        assert build(record_type).message()


def test_messages_follow_the_house_style():
    """Sentence case, no trailing period: see journal.md."""
    for record_type in all_record_types():
        message = build(record_type).message()
        assert not message.endswith("."), record_type.__name__
        assert message == message.strip(), record_type.__name__
        assert "()" not in message, record_type.__name__


def test_numbers_are_rendered_in_the_trailing_group():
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


def test_empty_detail_leaves_no_dangling_parentheses():
    assert records.IdentifyNoCollectionMatch(
        artist="Sault", title="Wildfires"
    ).message() == ('No collection match: Sault — "Wildfires"')


# -- writing ------------------------------------------------------------------


def test_writes_one_line_per_record_with_seq_and_t(tmp_path):
    clock = iter([0.0, 1.5, 4.25])
    written = journal.configure(tmp_path / "s.jsonl", clock=lambda: next(clock, 9.0))
    written.write(records.SessionRunning(state="idle"))
    written.write(records.SourceExhausted())
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert [entry["seq"] for entry in lines] == [1, 2]
    assert [entry["kind"] for entry in lines] == ["session.running", "source.exhausted"]
    # t is measured from the journal's epoch, the clock's first reading.
    assert [entry["t"] for entry in lines] == [1.5, 4.25]
    assert lines[0]["state"] == "idle"


def test_the_log_line_is_the_records_own_message(tmp_path, caplog):
    written = journal.configure(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        record = records.CollectionLoaded(releases=61)
        written.write(record)
    assert caplog.messages == [record.message()]
    written.close()


def test_the_journal_is_not_filtered_by_log_level(tmp_path, caplog):
    """``-v`` decides what the terminal shows, never what is journaled."""
    written = journal.configure(tmp_path / "s.jsonl")
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        written.write(records.GapHeld())  # a debug-level record
    written.close()

    assert caplog.messages == []
    assert [entry["kind"] for entry in read(tmp_path / "s.jsonl")] == ["gap.held"]


def test_an_unconfigured_journal_logs_without_a_file(caplog):
    journal.configure(None)
    with caplog.at_level(logging.INFO, logger="record_keeper"):
        journal.write(records.SourceExhausted())
    assert caplog.messages == ["Source exhausted; stopping"]
    assert journal.current().path is None


def test_elapsed_converts_a_monotonic_reading(tmp_path):
    clock = iter([100.0])
    written = journal.configure(tmp_path / "s.jsonl", clock=lambda: next(clock, 0.0))
    assert written.elapsed(112.5) == 12.5
    written.close()


def test_non_json_values_are_encoded(tmp_path):
    from pathlib import Path

    written = journal.configure(tmp_path / "s.jsonl")
    written.write(records.RecordingStarted(path=str(Path("a/b.wav"))))
    written.write(
        records.Levels(block_ms=100, dbfs=(-52.3, -51.0), floor=None, state="playing")
    )
    written.close()

    lines = read(tmp_path / "s.jsonl")
    assert lines[0]["path"] == "a/b.wav"
    assert lines[1]["dbfs"] == [-52.3, -51.0]
    # A None field is left out rather than written as a null; readers reach
    # it through .get either way.
    assert "floor" not in lines[1]
    assert lines[1].get("floor") is None


# -- secrets ------------------------------------------------------------------


def test_secrets_never_reach_the_journal(tmp_path):
    config = Config(
        secrets=Secrets(
            acr_access_key="ACRKEY-shouldnotappear",
            acr_access_secret="ACRSECRET-shouldnotappear",
            discogs_token="DISCOGS-shouldnotappear",
        )
    )
    written = journal.configure(tmp_path / "s.jsonl")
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
    assert json.loads(body)["config"]["state"]["music_threshold_dbfs"] == -44.0


# -- retention ----------------------------------------------------------------


def test_prune_keeps_the_newest_journals(tmp_path):
    for name in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")
    journal.prune(tmp_path, keep=2)
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == [
        "20260102-000000.jsonl",
        "20260103-000000.jsonl",
    ]


def test_prune_ignores_a_missing_directory(tmp_path):
    journal.prune(tmp_path / "absent", keep=2)


@pytest.fixture(autouse=True)
def _restore_default_journal():
    yield
    journal.configure(None)


# -- fixtures -----------------------------------------------------------------


def a_fixture(**overrides):
    from record_keeper.journal.fixture import Fixture, TruthAcr
    from record_keeper.models import Release, Track

    return Fixture(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(
                Track("A1", "A", 1, "Mama Bling", 221_000),
                Track("A2", "A", 2, "Dogs", None),
            ),
        ),
        block_ms=100,
        levels=[-52.3, -51.0, -83.1] * 7,
        track_starts=[(1.5, "A1"), (2.0, "A2")],
        anchors={"A1": "fingerprint", "A2": "manual"},
        acr_reports=[(2.1, TruthAcr(position="A2", duration_ms=228_000, score=61))],
        **overrides,
    )


def test_a_fixture_round_trips(tmp_path):
    from record_keeper.journal import fixture

    original = a_fixture()
    fixture.write(tmp_path / "data.jsonl", original)
    back = fixture.load(tmp_path / "data.jsonl")

    assert back.release == original.release
    assert back.levels == original.levels
    assert back.track_starts == original.track_starts
    assert back.anchors == original.anchors
    assert back.acr_reports == original.acr_reports


def test_a_fixture_is_a_journal(tmp_path):
    """Same reserved keys and record kinds as a session's own journal."""
    from record_keeper.journal import fixture

    fixture.write(tmp_path / "data.jsonl", a_fixture())
    lines = read(tmp_path / "data.jsonl")

    assert all({"seq", "t", "kind"} <= line.keys() for line in lines)
    assert [line["seq"] for line in lines] == list(range(1, len(lines) + 1))
    assert [line["t"] for line in lines] == sorted(line["t"] for line in lines)
    assert {line["kind"] for line in lines} == {
        "collection.release",
        "truth.acr",
        "truth.track_start",
        "levels",
    }


def test_a_header_is_carried_through_verbatim(tmp_path):
    from record_keeper.journal import fixture

    header = [{"seq": 99, "t": 0.0, "kind": "session.started", "version": "0.1.0"}]
    fixture.write(tmp_path / "data.jsonl", a_fixture(), header=header)

    first = read(tmp_path / "data.jsonl")[0]
    assert first["kind"] == "session.started"
    assert first["version"] == "0.1.0"
    assert first["seq"] == 1  # renumbered into the file's own sequence


def test_loading_a_fixture_without_a_release_is_an_error(tmp_path):
    from record_keeper.journal import fixture

    (tmp_path / "data.jsonl").write_text(
        '{"seq": 1, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-50.0]}\n'
    )
    with pytest.raises(ValueError, match="no collection.release"):
        fixture.load(tmp_path / "data.jsonl")


def test_a_truncated_final_line_is_skipped(tmp_path):
    """A session killed mid-write still has a journal worth reading."""
    from record_keeper.journal import fixture

    fixture.write(tmp_path / "data.jsonl", a_fixture())
    body = (tmp_path / "data.jsonl").read_text()
    (tmp_path / "data.jsonl").write_text(body + '{"seq": 99, "t": 1.0, "ki')

    assert fixture.load(tmp_path / "data.jsonl").release.discogs_id == 1
