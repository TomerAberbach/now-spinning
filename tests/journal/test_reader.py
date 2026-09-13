from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from now_spinning.journal import entries
from now_spinning.journal.reader import Line, Span, lines, trace


def a_file(path: Path, *raws: dict[str, Any]) -> Path:
    path.write_text("\n".join(json.dumps(raw) for raw in raws) + "\n")
    return path


def test_lines_are_parsed_with_their_coordinates(tmp_path: Path) -> None:
    path = a_file(
        tmp_path / "s.jsonl",
        {"seq": 1, "t": 0.5, "kind": "gap.held"},
        {"seq": 2, "t": 1.0, "kind": "future.kind", "x": 1},
    )

    assert list(lines(path)) == [
        Line(seq=1, t=0.5, entry=entries.GapHeld()),
        Line(
            seq=2,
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
            Span(0.0, 1000, (-83.0,)),
            Span(1.0, 100, (-52.0, -51.0)),
        ]
    )
    assert laid == (100, [-83.0] * 10 + [-52.0, -51.0])


def test_a_hole_in_the_trace_holds_the_level_before_it() -> None:
    laid = trace([Span(0.0, 100, (-50.0, -49.0)), Span(0.5, 100, (-80.0,))])
    assert laid == (100, [-50.0, -49.0, -49.0, -49.0, -49.0, -80.0])


def test_a_session_entry_spans_the_blocks_ending_at_its_t() -> None:
    span = Span.ending_at(1.0, 100, (-50.0,) * 10)
    assert span.start_t == 0.0
    assert trace([span]) == (100, [-50.0] * 10)


def test_a_span_before_the_origin_is_cut_at_it() -> None:
    laid = trace([Span(-0.2, 100, (-50.0, -49.0, -48.0))])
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


def test_a_dropped_qualifier_flag_reads_as_the_title_form(tmp_path: Path) -> None:
    path = a_file(
        tmp_path / "s.jsonl",
        {
            "seq": 1,
            "t": 0.5,
            "kind": "identify.below_min_confidence",
            "artist": "A",
            "title": "T",
            "confidence": 30.0,
            "min_confidence": 50.0,
            "in_collection": True,
            "dropped_qualifier": True,
        },
    )

    assert [line.entry for line in lines(path)] == [
        entries.IdentifyBelowMinConfidence(
            artist="A",
            title="T",
            confidence=30.0,
            min_confidence=50.0,
            in_collection=True,
            title_form="unqualified",
        )
    ]
