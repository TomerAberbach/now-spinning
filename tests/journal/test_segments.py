"""One journal file per record played, and where the boundary falls."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from record_keeper import journal
from record_keeper.catalog.release import Release, Track
from record_keeper.config import Config
from record_keeper.journal import records
from record_keeper.journal.segments import JournalSegmenter, slug

MARBLED = Release(
    discogs_id=1,
    title="Marbled",
    artist="Abhi the Nomad",
    tracks=(
        Track("A1", "A", 1, "Mama Bling", 221_000),
        Track("B1", "B", 2, "Sex n' Drugs", 195_000),
        Track("C1", "C", 3, "Somedays", 204_000),
    ),
)
UNTOLD = Release(
    discogs_id=2,
    title="Untold",
    artist="Sault",
    tracks=(Track("A1", "A", 1, "Wildfires", 180_000),),
)
# A CD-style tracklist: bare numbers, so no side letters to compare.
SIDELESS = Release(
    discogs_id=3,
    title="Nothing",
    artist="Nobody",
    tracks=(Track("1", "", 1, "One", 100_000), Track("2", "", 2, "Two", 100_000)),
)


def track(release: Release, position: str) -> Track:
    return next(t for t in release.tracks if t.position == position)


def journals(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.glob("*.jsonl"))


def kinds(path: Path) -> list[str]:
    return [json.loads(line)["kind"] for line in path.read_text().splitlines()]


def a_segmenter(directory: Path, *, keep: int = 50) -> JournalSegmenter:
    """A segmenter whose clocks are ours: one wall-clock minute per file."""
    minute = iter(range(1, 60))
    return JournalSegmenter(
        directory,
        keep=keep,
        version="0.1.0",
        config=Config().snapshot(),
        clock=lambda: 0.0,
        wall_clock=lambda: datetime(2026, 7, 28, 21, next(minute), 0, tzinfo=UTC),
    )


def plays(segments: JournalSegmenter, release: Release, position: str) -> bool:
    """A needle drop that ACR then places. Returns whether a file was split."""
    segments.playback_began(0.0)
    return segments.identified(release, track(release, position))


@pytest.fixture(autouse=True)
def _restore_default_journal():
    yield
    journal.configure(None)


# -- one file per record ------------------------------------------------------


def test_a_run_opens_one_journal_named_for_the_record(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))

    assert journals(tmp_path) == ["20260728-210000.jsonl"]
    assert not plays(segments, MARBLED, "A1")
    # The file the run opened is this record's; it is only renamed.
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_next_side_continues_the_same_file(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    assert not plays(segments, MARBLED, "B1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]

    # And the side after that, on a two-record set.
    segments.playback_ended(played=True)
    assert not plays(segments, MARBLED, "C1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_same_side_again_continues_the_same_file(tmp_path: Path) -> None:
    """A needle lifted long enough to settle to idle, then dropped back."""
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    assert not plays(segments, MARBLED, "A1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_a_different_record_starts_a_new_file(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    assert plays(segments, UNTOLD, "A1")
    assert journals(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210100-sault-untold.jsonl",
    ]


def test_a_side_out_of_order_starts_a_new_file(tmp_path: Path) -> None:
    """Side A after side B is a record going back on, not a side flip."""
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "B1")
    segments.playback_ended(played=True)

    assert plays(segments, MARBLED, "A1")
    assert len(journals(tmp_path)) == 2


def test_a_sideless_tracklist_never_flips(tmp_path: Path) -> None:
    """No side letters to compare, so only the same record continues."""
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, SIDELESS, "1")
    segments.playback_ended(played=True)

    assert not plays(segments, SIDELESS, "2")
    assert len(journals(tmp_path)) == 1


# -- what never got identified ------------------------------------------------


def test_a_false_start_stays_in_the_file(tmp_path: Path) -> None:
    """An onset that never became music took nothing off the shelf."""
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    segments.playback_began(0.0)
    segments.playback_ended(played=False)
    assert len(journals(tmp_path)) == 1

    # And the record is still the file's, so its next side continues it.
    assert not plays(segments, MARBLED, "B1")
    assert len(journals(tmp_path)) == 1


def test_a_side_nobody_identified_gets_its_own_file(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    segments.playback_began(0.0)
    segments.playback_ended(played=True)
    assert journals(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210100.jsonl",
    ]

    # A file holding a side nobody could name is spoken for: the next record
    # is not that one, whatever it turns out to be.
    assert plays(segments, MARBLED, "A1")
    assert len(journals(tmp_path)) == 3


def test_a_hold_settles_once_it_outlasts_the_identify_budget(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    segments.playback_began(0.0)
    segments.poll(100.0)
    assert len(journals(tmp_path)) == 1  # still holding
    segments.poll(1000.0)
    assert len(journals(tmp_path)) == 2


# -- the held records ---------------------------------------------------------


def test_records_written_while_held_land_in_the_file_that_wins(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)

    segments.playback_began(0.0)
    journal.write(records.SourceExhausted())
    segments.identified(UNTOLD, track(UNTOLD, "A1"))
    journal.close()

    first, second = (tmp_path / name for name in journals(tmp_path))
    # The old file ends by naming its successor; the record written while the
    # needle was down went to the successor, not to it.
    assert kinds(first)[-1] == "journal.split"
    assert "source.exhausted" not in kinds(first)
    assert kinds(second)[:3] == ["session.started", "journal.held", "source.exhausted"]


def test_a_new_file_says_which_one_it_continues(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    plays(segments, MARBLED, "A1")
    segments.playback_ended(played=True)
    plays(segments, UNTOLD, "A1")
    journal.close()

    first, second = journals(tmp_path)
    header = json.loads((tmp_path / second).read_text().splitlines()[0])
    assert header["previous"] == first
    assert header["config"]["state"]["music_threshold_dbfs"] == -44.0

    split = json.loads((tmp_path / first).read_text().splitlines()[-1])
    assert (split["path"], split["reason"]) == (second, "different_record")


# -- retention ----------------------------------------------------------------


def test_each_new_file_prunes_the_directory(tmp_path: Path) -> None:
    segments = a_segmenter(tmp_path, keep=2)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    for release in (MARBLED, UNTOLD, MARBLED):
        plays(segments, release, "A1")
        segments.playback_ended(played=True)

    assert len(journals(tmp_path)) == 2


# -- names --------------------------------------------------------------------


def test_a_slug_is_the_artist_and_title(tmp_path: Path) -> None:
    assert slug(MARBLED) == "abhi-the-nomad-marbled"
    assert slug(UNTOLD) == "sault-untold"


def test_a_slug_survives_punctuation_and_length() -> None:
    release = Release(
        discogs_id=4,
        title="…Ho! (Deluxe Edition, Remastered 2019)",
        artist="Sun Ra & His Solar-Myth Arkestra",
        tracks=(),
    )
    name = slug(release)
    assert name.startswith("sun-ra-his-solar-myth-arkestra-ho-deluxe")
    assert len(name) <= 48
    assert name == name.strip("-")


# -- against a real session ---------------------------------------------------


async def test_a_whole_record_replays_into_one_journal(tmp_path: Path) -> None:
    """Side A, idle, side B: one record, so one file — driven by the real
    orchestrator over a real session, not by calling the hooks by hand."""
    from record_keeper.journal import fixture
    from tests.paths import EXAMPLES
    from tests.replay import _CapturingSink, drive

    example = fixture.load(EXAMPLES / "ghibli" / "data.jsonl")  # a four-sided set
    segments = a_segmenter(tmp_path)
    segments.start(datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC))
    await drive(example, _CapturingSink, segments=segments)
    journal.close()

    (name,) = journals(tmp_path)
    assert name.startswith("20260728-210000-")
    written = kinds(tmp_path / name)
    # Every side after the first was held and then let into the same file.
    assert written.count("journal.held") == 4
    assert written.count("journal.split") == 0
    assert "identify.accepted" in written
