from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from now_spinning.journal import entries
from now_spinning.journal.reader import LevelRun, Line, lay, lines, trace


def test_lines_are_parsed_with_their_coordinates(tmp_path: Path) -> None:
    path = a_file(
        tmp_path / "s.jsonl",
        {"seq": 1, "t": 0.5, "kind": "gap.held"},
        {"seq": 2, "t": 1.0, "kind": "future.kind", "x": 1},
    )

    assert list(lines(path)) == [
        Line(t=0.5, entry=entries.GapHeld()),
        Line(
            t=1.0,
            entry=entries.Unknown(
                kind="future.kind",
                raw={"seq": 2, "t": 1.0, "kind": "future.kind", "x": 1},
            ),
        ),
    ]


def test_an_empty_trace_is_at_the_default_resolution() -> None:
    assert trace([]) == (100, [])


def test_a_coarse_span_holds_its_level_for_the_blocks_it_stands_in_for() -> None:
    laid = trace(
        [
            LevelRun(0.0, 1000, (-83.0,)),
            LevelRun(1.0, 100, (-52.0, -51.0)),
        ]
    )
    assert laid == (100, [-83.0] * 10 + [-52.0, -51.0])


def test_a_hole_in_the_trace_holds_the_level_before_it() -> None:
    laid = trace([LevelRun(0.0, 100, (-50.0, -49.0)), LevelRun(0.5, 100, (-80.0,))])
    assert laid == (100, [-50.0, -49.0, -49.0, -49.0, -49.0, -80.0])


def test_a_live_levels_entry_spans_the_blocks_ending_at_its_t() -> None:
    run = LevelRun.ending_at(1.0, 100, (-50.0,) * 10)
    assert run.start_t == 0.0
    assert trace([run]) == (100, [-50.0] * 10)


def test_a_span_before_the_origin_is_cut_at_it() -> None:
    laid = trace([LevelRun(-0.2, 100, (-50.0, -49.0, -48.0))])
    assert laid == (100, [-48.0])


def test_an_optional_field_the_writer_left_off_parses_as_none(tmp_path: Path) -> None:
    path = a_file(
        tmp_path / "s.jsonl",
        {
            "seq": 1,
            "t": 0.5,
            "kind": "playhead.resume",
            "gap": "spurious",
            "advanced": False,
            "offset_ms": 1000,
        },
    )

    assert [line.entry for line in lines(path)] == [
        entries.PlayheadResume(
            gap="spurious", advanced=False, ask=None, offset_ms=1000, duration_ms=None
        )
    ]


def test_a_track_ended_without_record_ended_parses_as_not_ending_it(
    tmp_path: Path,
) -> None:
    path = a_file(
        tmp_path / "s.jsonl",
        {
            "seq": 1,
            "t": 0.5,
            "kind": "event.track_ended",
            "at": "2026-08-08T21:30:00+00:00",
            "side_ended": True,
        },
    )

    assert [line.entry for line in lines(path)] == [
        entries.EventTrackEnded(
            at="2026-08-08T21:30:00+00:00", side_ended=True, record_ended=False
        )
    ]


def a_file(path: Path, *raws: dict[str, Any]) -> Path:
    path.write_text("\n".join(json.dumps(raw) for raw in raws) + "\n")
    return path


@pytest.mark.parametrize(
    "blocks, levels",
    [
        (range(2, 4), [-49.0, -49.0]),
        (range(3, 6), [-49.0, -49.0, -80.0]),
        (range(5, 9), [-80.0]),
    ],
    ids=["all a hole", "a leading hole", "past the end"],
)
def test_a_window_is_laid_as_the_whole_is(blocks: range, levels: list[float]) -> None:
    runs = [LevelRun(0.0, 100, (-50.0, -49.0)), LevelRun(0.5, 100, (-80.0,))]

    assert lay(runs, 100, blocks) == levels
    assert trace(runs)[1][blocks.start : blocks.stop] == levels
