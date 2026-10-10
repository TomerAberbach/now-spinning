from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from now_spinning import example
from now_spinning.collection.release import Release, Track
from now_spinning.example import (
    Anchor,
    Example,
    TrackStart,
    TruthIdentification,
    load,
    write,
)


def test_the_noise_floor_survives_a_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "data.jsonl"

    write(path, with_floor(-95.7))

    assert load(path).noise_floor_dbfs == -95.7


def test_an_example_recording_no_noise_floor_loads_without_one(tmp_path: Path) -> None:
    path = tmp_path / "data.jsonl"

    write(path, with_floor(None))

    assert load(path).noise_floor_dbfs is None


def with_floor(noise_floor_dbfs: float | None) -> Example:
    return Example(
        release=RELEASE,
        block_ms=100,
        levels=[-80.0] * 10,
        track_starts=[TrackStart(0.0, "A1", Anchor.FINGERPRINT)],
        noise_floor_dbfs=noise_floor_dbfs,
    )


RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=200_000),),
)


def test_an_example_round_trips(tmp_path: Path) -> None:
    original_example = an_example()
    example.write(tmp_path / "data.jsonl", original_example)
    loaded_example = example.load(tmp_path / "data.jsonl")

    assert loaded_example.release == original_example.release
    assert loaded_example.levels == original_example.levels
    assert loaded_example.track_starts == original_example.track_starts
    assert loaded_example.identifications == original_example.identifications


def test_an_example_is_a_journal(tmp_path: Path) -> None:
    example.write(tmp_path / "data.jsonl", an_example())
    raw_lines = read(tmp_path / "data.jsonl")

    assert all({"seq", "t", "kind"} <= raw_line.keys() for raw_line in raw_lines)
    assert [raw_line["seq"] for raw_line in raw_lines] == list(
        range(1, len(raw_lines) + 1)
    )
    assert [raw_line["t"] for raw_line in raw_lines] == sorted(
        raw_line["t"] for raw_line in raw_lines
    )
    assert {raw_line["kind"] for raw_line in raw_lines} == {
        "collection.release",
        "truth.identification",
        "truth.track_start",
        "levels",
    }


def test_a_header_is_carried_through_verbatim(tmp_path: Path) -> None:
    header = [{"seq": 99, "t": 0.0, "kind": "process.started", "version": "0.1.0"}]
    example.write(tmp_path / "data.jsonl", an_example(), header=header)

    first_raw_line = read(tmp_path / "data.jsonl")[0]
    assert first_raw_line["kind"] == "process.started"
    assert first_raw_line["version"] == "0.1.0"
    assert first_raw_line["seq"] == 1


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_loading_an_example_without_a_release_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "data.jsonl").write_text(
        '{"seq": 1, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-50.0]}\n'
    )
    with pytest.raises(ValueError, match="no collection.release"):
        example.load(tmp_path / "data.jsonl")


def test_a_coarse_level_entry_expands_to_the_traces_own_resolution(
    tmp_path: Path,
) -> None:
    path = a_file(
        tmp_path / "data.jsonl",
        RELEASE_LINE,
        {"seq": 2, "t": 0.0, "kind": "levels", "block_ms": 1000, "dbfs": [-83.0]},
        {"seq": 3, "t": 1.0, "kind": "levels", "block_ms": 100, "dbfs": [-52.0, -51.0]},
    )

    loaded_example = example.load(path)
    assert loaded_example.block_ms == 100
    assert loaded_example.levels == [-83.0] * 10 + [-52.0, -51.0]


def test_a_levels_entry_is_laid_out_from_its_own_t(tmp_path: Path) -> None:
    path = a_file(
        tmp_path / "data.jsonl",
        RELEASE_LINE,
        {"seq": 2, "t": 0.0, "kind": "levels", "block_ms": 100, "dbfs": [-80.0, -80.0]},
        {"seq": 3, "t": 0.4, "kind": "levels", "block_ms": 100, "dbfs": [-50.0, -50.0]},
    )

    assert example.load(path).levels == [-80.0, -80.0, -80.0, -80.0, -50.0, -50.0]


def test_an_identification_written_with_a_score_reads_as_a_confidence(
    tmp_path: Path,
) -> None:
    path = a_file(
        tmp_path / "data.jsonl",
        RELEASE_LINE,
        {
            "seq": 2,
            "t": 3.0,
            "kind": "truth.identification",
            "position": "A1",
            "score": 42,
        },
    )

    assert example.load(path).identifications == [
        (3.0, TruthIdentification(position="A1", confidence=42))
    ]


def a_file(path: Path, *raw_lines: dict[str, Any]) -> Path:
    path.write_text("\n".join(json.dumps(raw_line) for raw_line in raw_lines) + "\n")
    return path


RELEASE_LINE = {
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


def test_a_truncated_final_line_is_skipped(tmp_path: Path) -> None:
    example.write(tmp_path / "data.jsonl", an_example())
    body = (tmp_path / "data.jsonl").read_text()
    (tmp_path / "data.jsonl").write_text(body + '{"seq": 99, "t": 1.0, "ki')

    assert example.load(tmp_path / "data.jsonl").release.discogs_id == 1


def an_example(**overrides: Any) -> Example:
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
        track_starts=[
            TrackStart(1.5, "A1", Anchor.FINGERPRINT),
            TrackStart(2.0, "A2", Anchor.MANUAL),
        ],
        identifications=[
            (
                2.1,
                TruthIdentification(position="A2", duration_ms=228_000, confidence=61),
            )
        ],
        **overrides,
    )


def test_an_example_rejects_a_start_its_tracklist_lacks() -> None:
    with pytest.raises(ValueError, match="track starts at B9"):
        Example(
            release=Release(1, "Marbled", "Abhi the Nomad", (Track("A1", "x"),)),
            block_ms=100,
            levels=[],
            track_starts=[TrackStart(0.0, "B9")],
        )
