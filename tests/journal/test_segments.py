"""One journal file per record played, and where the boundary falls."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import journal
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.journal import entries
from now_spinning.journal.segments import prune, slug

MARBLED = Release(
    discogs_id=1,
    title="Marbled",
    artist="Abhi the Nomad",
    tracks=(
        Track("A1", "Mama Bling", 221_000),
        Track("B1", "Sex n' Drugs", 195_000),
        Track("C1", "Somedays", 204_000),
    ),
)
UNTOLD = Release(
    discogs_id=2,
    title="Untold",
    artist="Sault",
    tracks=(Track("A1", "Wildfires", 180_000),),
)
# Several tracks to a side, so a re-drop can land ahead of or behind where
# the needle left off.
LONG_SIDE = Release(
    discogs_id=4,
    title="Long Side",
    artist="A Band",
    tracks=(
        Track("A1", "One", 200_000),
        Track("A2", "Two", 200_000),
        Track("A3", "Three", 200_000),
    ),
)
# A CD-style tracklist: bare numbers, so no side letters to compare.
SIDELESS = Release(
    discogs_id=3,
    title="Nothing",
    artist="Nobody",
    tracks=(Track("1", "One", 100_000), Track("2", "Two", 100_000)),
)


def track(release: Release, position: str) -> Track:
    return next(t for t in release.tracks if t.position == position)


def journals(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.glob("*.jsonl"))


def kinds(path: Path) -> list[str]:
    return [json.loads(line)["kind"] for line in path.read_text().splitlines()]


def a_journal(directory: Path, *, keep: int = 50) -> None:
    """Install a journal whose clocks are ours: one wall-clock minute per file."""
    minute = iter(range(1, 60))
    journal.start(
        directory,
        datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC),
        keep=keep,
        version="0.1.0",
        config=Config().snapshot(),
        wall_clock=lambda: datetime(2026, 7, 28, 21, next(minute), 0, tzinfo=UTC),
    )


def playing(release: Release, position: str) -> journal.NamedRecord:
    """What the journal is told, for a release and one of its positions."""
    return journal.NamedRecord(
        release_id=release.discogs_id,
        artist=release.artist,
        title=release.title,
        side=track(release, position).side,
        track_index=track(release, position).index,
    )


def plays(release: Release, position: str) -> None:
    """A needle drop that an identification then places."""
    journal.playback_began()
    journal.identified(playing(release, position))


# -- one file per record ------------------------------------------------------


def test_a_run_opens_one_journal_named_for_the_record(tmp_path: Path) -> None:
    a_journal(tmp_path)

    assert journals(tmp_path) == ["20260728-210000.jsonl"]
    plays(MARBLED, "A1")
    # The file the run opened is this record's; it is only renamed.
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_next_side_continues_the_same_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(MARBLED, "B1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]

    # And the side after that, on a two-record set.
    journal.playback_ended(played=True)
    plays(MARBLED, "C1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_same_side_again_continues_the_same_file(tmp_path: Path) -> None:
    """A needle lifted long enough to settle to idle, then dropped back."""
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    assert journals(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_a_side_played_again_starts_a_new_file(tmp_path: Path) -> None:
    """A journal holds one playthrough, and the top of the side starts one."""
    a_journal(tmp_path)
    plays(LONG_SIDE, "A1")
    journal.playback_ended(played=True)
    plays(LONG_SIDE, "A3")  # the side runs on
    journal.playback_ended(played=True)

    plays(LONG_SIDE, "A1")  # and is put on again

    assert journals(tmp_path) == [
        "20260728-210000-a-band-long-side.jsonl",
        "20260728-210100-a-band-long-side.jsonl",
    ]


def test_a_re_drop_further_into_the_side_continues_the_same_file(
    tmp_path: Path,
) -> None:
    # A lift and a re-drop where the needle left off, or past it: the same
    # playthrough, however long the lift lasted.
    a_journal(tmp_path)
    plays(LONG_SIDE, "A1")
    journal.playback_ended(played=True)

    plays(LONG_SIDE, "A3")

    assert journals(tmp_path) == ["20260728-210000-a-band-long-side.jsonl"]


def test_a_different_record_starts_a_new_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(UNTOLD, "A1")
    assert journals(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210100-sault-untold.jsonl",
    ]


def test_a_side_out_of_order_starts_a_new_file(tmp_path: Path) -> None:
    """Side A after side B is a record going back on, not a side flip."""
    a_journal(tmp_path)
    plays(MARBLED, "B1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    assert len(journals(tmp_path)) == 2


def test_a_side_out_of_order_splits_on_the_side_not_on_the_record(
    tmp_path: Path,
) -> None:
    """The record is the one the file already holds, and the reason says so."""
    a_journal(tmp_path)
    plays(MARBLED, "B1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    journal.close()

    first, second = journals(tmp_path)
    split = json.loads((tmp_path / first).read_text().splitlines()[-1])
    assert (split["path"], split["reason"]) == (second, "out_of_order")


def test_a_sideless_tracklist_never_flips(tmp_path: Path) -> None:
    """No side letters to compare, so only the same record continues."""
    a_journal(tmp_path)
    plays(SIDELESS, "1")
    journal.playback_ended(played=True)

    plays(SIDELESS, "2")
    assert len(journals(tmp_path)) == 1


# -- what never got identified ------------------------------------------------


def test_a_false_start_stays_in_the_file(tmp_path: Path) -> None:
    """An onset that never became music took nothing off the shelf."""
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.playback_ended(played=False)
    assert len(journals(tmp_path)) == 1

    # And the record is still the file's, so its next side continues it.
    plays(MARBLED, "B1")
    assert len(journals(tmp_path)) == 1


def test_a_side_nobody_identified_gets_its_own_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.playback_ended(played=True)
    assert journals(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210100.jsonl",
    ]

    # A file holding a side nobody could name is spoken for: the next record
    # is not that one, whatever it turns out to be.
    plays(MARBLED, "A1")
    assert len(journals(tmp_path)) == 3


def test_a_hold_still_open_at_exit_lands_in_the_open_file(tmp_path: Path) -> None:
    """A process stopped mid-hold writes the held entries out rather than
    dropping them, into the file it was holding for."""
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.write(entries.SourceExhausted())
    journal.close()

    (name,) = journals(tmp_path)
    assert kinds(tmp_path / name)[-2:] == ["journal.held", "source.exhausted"]


# -- the held entries ---------------------------------------------------------


def test_entries_written_while_held_land_in_the_file_that_wins(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.write(entries.SourceExhausted())
    journal.identified(playing(UNTOLD, "A1"))
    journal.close()

    first, second = (tmp_path / name for name in journals(tmp_path))
    # The old file ends by naming its successor; the entry written while the
    # needle was down went to the successor, not to it.
    assert kinds(first)[-1] == "journal.split"
    assert "source.exhausted" not in kinds(first)
    assert kinds(second)[:3] == ["session.started", "journal.held", "source.exhausted"]


def test_a_new_file_says_which_one_it_continues(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    plays(UNTOLD, "A1")
    journal.close()

    first, second = journals(tmp_path)
    header = json.loads((tmp_path / second).read_text().splitlines()[0])
    assert header["previous"] == first
    assert header["config"]["turntable"]["min_music_dbfs"] == -44.0

    split = json.loads((tmp_path / first).read_text().splitlines()[-1])
    assert (split["path"], split["reason"]) == (second, "different_record")


# -- retention ----------------------------------------------------------------


def test_each_new_file_prunes_the_directory(tmp_path: Path) -> None:
    a_journal(tmp_path, keep=2)
    for release in (MARBLED, UNTOLD, MARBLED):
        plays(release, "A1")
        journal.playback_ended(played=True)

    assert len(journals(tmp_path)) == 2


def test_prune_keeps_the_newest_journals(tmp_path: Path) -> None:
    for name in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")
    prune(tmp_path, keep=2)
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == [
        "20260102-000000.jsonl",
        "20260103-000000.jsonl",
    ]


def test_prune_deletes_unnamed_journals_first(tmp_path: Path) -> None:
    """A restart loop leaves boot journals that named no record; those go
    before a journal anyone would go looking for."""
    for name in (
        "20260101-000000-abhi-the-nomad-marbled",
        "20260102-000000",
        "20260103-000000",
    ):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")
    prune(tmp_path, keep=2)
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == [
        "20260101-000000-abhi-the-nomad-marbled.jsonl",
        "20260103-000000.jsonl",
    ]


def test_prune_ignores_a_missing_directory(tmp_path: Path) -> None:
    prune(tmp_path / "absent", keep=2)


# -- names --------------------------------------------------------------------


def test_a_slug_is_the_artist_and_title(tmp_path: Path) -> None:
    assert slug("Abhi the Nomad Marbled") == "abhi-the-nomad-marbled"
    assert slug("Sault Untold") == "sault-untold"


def test_a_slug_survives_punctuation_and_length() -> None:
    release = Release(
        discogs_id=4,
        title="…Ho! (Deluxe Edition, Remastered 2019)",
        artist="Sun Ra & His Solar-Myth Arkestra",
        tracks=(),
    )
    name = slug(f"{release.artist} {release.title}")
    assert name.startswith("sun-ra-his-solar-myth-arkestra-ho-deluxe")
    assert len(name) <= 48
    assert name == name.strip("-")


def test_a_record_with_nothing_to_slug_is_named_by_its_release_id(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    unsluggable = Release(
        discogs_id=7, title="…", artist="—", tracks=(Track("A1", "x", 1),)
    )
    plays(unsluggable, "A1")

    assert journals(tmp_path) == ["20260728-210000-release-7.jsonl"]


# -- against a real session ---------------------------------------------------


async def test_a_whole_record_replays_into_one_journal(tmp_path: Path) -> None:
    """Side A, idle, side B: one record, so one file — driven by the real
    session over a real example, not by calling the hooks by hand."""
    from now_spinning.replay import CapturingSink, drive, example
    from tests.paths import EXAMPLES

    example = example.load(EXAMPLES / "ghibli" / "data.jsonl")  # a four-sided set
    a_journal(tmp_path)
    await drive(example, CapturingSink)
    journal.close()

    (name,) = journals(tmp_path)
    assert name.startswith("20260728-210000-")
    written = kinds(tmp_path / name)
    # Every side after the first was held and then let into the same file.
    assert written.count("journal.held") == 4
    assert written.count("journal.split") == 0
    assert "identify.accepted" in written
