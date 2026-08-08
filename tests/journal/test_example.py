"""The example format: what a journal cannot hold survives a round trip."""

from pathlib import Path

from now_spinning.collection.release import Release, Track
from now_spinning.journal.example import Example, load, write

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(Track(position="A1", index=1, title="One", duration_ms=200_000),),
)


def example(noise_floor_dbfs: float | None) -> Example:
    return Example(
        release=RELEASE,
        block_ms=100,
        levels=[-80.0] * 10,
        track_starts=[(0.0, "A1")],
        anchors={"A1": "fingerprint"},
        noise_floor_dbfs=noise_floor_dbfs,
    )


def test_the_noise_floor_survives_a_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "data.jsonl"

    write(path, example(-95.7))

    assert load(path).noise_floor_dbfs == -95.7


def test_an_example_recording_no_noise_floor_loads_without_one(tmp_path: Path) -> None:
    # Every example committed before the floor was recorded is one of these,
    # and each replays learning its own.
    path = tmp_path / "data.jsonl"

    write(path, example(None))

    assert load(path).noise_floor_dbfs is None
