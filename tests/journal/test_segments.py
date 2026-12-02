from __future__ import annotations

import json
import logging
import resource
import signal
import time
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.journal import entries
from now_spinning.journal.reader import of_kind
from now_spinning.journal.segments import prune, slug


def test_a_run_opens_one_journal_named_for_the_record(tmp_path: Path) -> None:
    a_journal(tmp_path)

    assert journal_names(tmp_path) == ["20260728-210000.jsonl"]
    plays(MARBLED, "A1")
    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_next_side_continues_the_same_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(MARBLED, "B1")
    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]

    journal.playback_ended(played=True)
    plays(MARBLED, "C1")
    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_the_same_side_again_continues_the_same_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_a_side_played_again_starts_a_new_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(LONG_SIDE, "A1")
    journal.playback_ended(played=True)
    plays(LONG_SIDE, "A3")
    journal.playback_ended(played=True)

    plays(LONG_SIDE, "A1")

    assert journal_names(tmp_path) == [
        "20260728-210000-a-band-long-side.jsonl",
        "20260728-210200-a-band-long-side.jsonl",
    ]


def test_the_same_side_again_after_an_hour_idle_starts_a_new_file(
    tmp_path: Path,
) -> None:
    seconds = [0.0]
    a_journal(tmp_path, clock=lambda: seconds[0])
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    seconds[0] = 3601.0

    plays(MARBLED, "A1")

    assert len(journal_names(tmp_path)) == 2


def test_the_next_side_after_an_hour_idle_starts_a_new_file(tmp_path: Path) -> None:
    seconds = [0.0]
    a_journal(tmp_path, clock=lambda: seconds[0])
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    seconds[0] = 3601.0

    plays(MARBLED, "B1")

    assert len(journal_names(tmp_path)) == 2


def test_a_re_drop_further_into_the_side_continues_the_same_file(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    plays(LONG_SIDE, "A1")
    journal.playback_ended(played=True)

    plays(LONG_SIDE, "A3")

    assert journal_names(tmp_path) == ["20260728-210000-a-band-long-side.jsonl"]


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


def test_a_different_record_starts_a_new_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    plays(UNTOLD, "A1")
    assert journal_names(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210200-sault-untold.jsonl",
    ]


def test_a_side_out_of_order_starts_a_new_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "B1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    assert len(journal_names(tmp_path)) == 2


def test_a_side_out_of_order_splits_on_the_side_not_on_the_record(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "B1")
    journal.playback_ended(played=True)

    plays(MARBLED, "A1")
    journal.close()

    first, second = journal_names(tmp_path)
    split = json.loads((tmp_path / first).read_text().splitlines()[-1])
    assert (split["path"], split["reason"]) == (second, "out_of_order")


def test_a_sideless_tracklist_never_flips(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(SIDELESS, "1")
    journal.playback_ended(played=True)

    plays(SIDELESS, "2")
    assert len(journal_names(tmp_path)) == 1


SIDELESS = Release(
    discogs_id=3,
    title="Nothing",
    artist="Nobody",
    tracks=(Track("1", "One", 100_000), Track("2", "Two", 100_000)),
)


def test_a_false_start_stays_in_the_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.playback_ended(played=False)
    assert len(journal_names(tmp_path)) == 1

    plays(MARBLED, "B1")
    assert len(journal_names(tmp_path)) == 1


def test_a_name_is_stamped_when_the_file_opened_by_the_clock_at_naming(
    tmp_path: Path,
) -> None:
    stale_boot_clock = datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC)
    seconds_open = [0.0]
    journal.start(
        tmp_path,
        stale_boot_clock,
        keep=50,
        version="0.1.0",
        config=Config().dump(),
        wall_clock=lambda: datetime(2026, 7, 28, 21, 10, 0, tzinfo=UTC),
        monotonic=lambda: seconds_open[0],
    )
    seconds_open[0] = 600.0

    plays(MARBLED, "A1")

    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_a_stamp_another_file_has_moves_on_a_second(tmp_path: Path) -> None:
    earlier = tmp_path / "20260728-210000.jsonl"
    earlier.write_text("{}\n")

    a_journal(tmp_path)

    assert journal_names(tmp_path) == [
        "20260728-210000.jsonl",
        "20260728-210001.jsonl",
    ]
    assert earlier.read_text() == "{}\n"


def test_a_name_that_cannot_be_given_leaves_the_file_unnamed(tmp_path: Path) -> None:
    a_journal(tmp_path)
    unnamed = journal.path()
    assert unnamed is not None
    unnamed.unlink()

    plays(MARBLED, "A1")

    assert journal.path() == unnamed


def test_a_side_nobody_identified_gets_its_own_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.playback_ended(played=True)
    assert journal_names(tmp_path) == [
        "20260728-210000-abhi-the-nomad-marbled.jsonl",
        "20260728-210200.jsonl",
    ]

    plays(MARBLED, "A1")
    assert len(journal_names(tmp_path)) == 3


def test_a_next_side_identified_late_continues_the_same_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.unidentified()
    journal.identified(named_release(MARBLED, "B1"))

    assert journal_names(tmp_path) == ["20260728-210000-abhi-the-nomad-marbled.jsonl"]


def test_a_side_unidentified_after_an_hour_idle_gets_its_own_file_at_once(
    tmp_path: Path,
) -> None:
    seconds = [0.0]
    a_journal(tmp_path, clock=lambda: seconds[0])
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    seconds[0] = 3601.0

    journal.playback_began()
    journal.unidentified()

    assert len(journal_names(tmp_path)) == 2


def test_an_unidentified_file_is_named_by_a_later_track_of_its_playback(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    journal.playback_began()
    journal.unidentified()

    journal.identified(named_release(MARBLED, "B1"))

    assert journal_names(tmp_path) == [
        "20260728-210000.jsonl",
        "20260728-210100-abhi-the-nomad-marbled.jsonl",
    ]


def test_a_hold_still_open_at_exit_lands_in_the_open_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.write(entries.SourceExhausted())
    journal.close()

    (name,) = journal_names(tmp_path)
    assert kinds(tmp_path / name)[-2:] == ["journal.held", "source.exhausted"]


def test_entries_written_while_held_land_in_the_file_that_wins(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.write(entries.SourceExhausted())
    journal.identified(named_release(UNTOLD, "A1"))
    journal.close()

    first, second = (tmp_path / name for name in journal_names(tmp_path))
    assert kinds(first)[-1] == "journal.split"
    assert "source.exhausted" not in kinds(first)
    assert kinds(second)[:3] == ["process.started", "journal.held", "source.exhausted"]


def test_a_new_file_says_which_one_it_continues(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    plays(UNTOLD, "A1")
    journal.close()

    first, second = journal_names(tmp_path)
    header = json.loads((tmp_path / second).read_text().splitlines()[0])
    assert header["previous"] == first
    assert header["config"]["turntable"]["min_music_dbfs"] == -44.0

    split = json.loads((tmp_path / first).read_text().splitlines()[-1])
    assert (split["path"], split["reason"]) == (second, "different_record")


def test_each_new_file_prunes_the_directory(tmp_path: Path) -> None:
    a_journal(tmp_path, keep=2)
    for release in (MARBLED, UNTOLD, MARBLED):
        plays(release, "A1")
        journal.playback_ended(played=True)

    assert len(journal_names(tmp_path)) == 2


def test_the_open_journal_outlives_a_split_at_the_limit(tmp_path: Path) -> None:
    a_journal(tmp_path, keep=2)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    journal.playback_began()
    journal.playback_ended(played=True)
    unnamed = "20260728-210200.jsonl"
    assert unnamed in journal_names(tmp_path)

    plays(UNTOLD, "A1")
    journal.close()

    assert journal_names(tmp_path) == [unnamed, "20260728-210300-sault-untold.jsonl"]
    assert kinds(tmp_path / unnamed)[-1] == "journal.split"
    header = json.loads(
        (tmp_path / "20260728-210300-sault-untold.jsonl").read_text().splitlines()[0]
    )
    assert header["previous"] == unnamed


def test_prune_keeps_the_newest_journals(tmp_path: Path) -> None:
    for name in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")
    prune(tmp_path, keep=2)
    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == [
        "20260102-000000.jsonl",
        "20260103-000000.jsonl",
    ]


def test_prune_deletes_unnamed_journals_first(tmp_path: Path) -> None:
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


def test_prune_spares_a_recent_unnamed_journal_over_an_older_named_one(
    tmp_path: Path,
) -> None:
    for name in (
        "20260101-000000-abhi-the-nomad-marbled",
        "20260102-000000-abhi-the-nomad-marbled",
        "20260103-000000-abhi-the-nomad-marbled",
        "20260104-000000-abhi-the-nomad-marbled",
        "20260105-000000",
    ):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")

    prune(tmp_path, keep=4)

    assert journal_names(tmp_path) == [
        "20260102-000000-abhi-the-nomad-marbled.jsonl",
        "20260103-000000-abhi-the-nomad-marbled.jsonl",
        "20260104-000000-abhi-the-nomad-marbled.jsonl",
        "20260105-000000.jsonl",
    ]


def test_prune_spares_the_open_journal_however_it_sorts(tmp_path: Path) -> None:
    for name in (
        "20260101-000000-abhi-the-nomad-marbled",
        "20260102-000000",
        "20260103-000000",
    ):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")

    prune(tmp_path, keep=2, open_path=tmp_path / "20260102-000000.jsonl")

    assert sorted(p.name for p in tmp_path.glob("*.jsonl")) == [
        "20260101-000000-abhi-the-nomad-marbled.jsonl",
        "20260102-000000.jsonl",
    ]


def test_prune_ignores_a_missing_directory(tmp_path: Path) -> None:
    prune(tmp_path / "absent", keep=2)


def test_prune_deletes_the_recordings_of_the_journals_it_deletes(
    tmp_path: Path,
) -> None:
    for name in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tmp_path / f"{name}.jsonl").write_text("{}\n")
        (tmp_path / f"{name}.wav").write_bytes(b"")
    (tmp_path / "20260101-000000.2.wav").write_bytes(b"")

    prune(tmp_path, keep=2)

    assert sorted(p.name for p in tmp_path.glob("*.wav")) == [
        "20260102-000000.wav",
        "20260103-000000.wav",
    ]


def test_a_recording_is_named_after_the_open_journal(tmp_path: Path) -> None:
    a_journal(tmp_path)

    with opened_recording() as recording:
        assert recording.path == tmp_path / "20260728-210000.wav"
        assert recording.path.exists()


def test_a_recording_is_renamed_with_its_journal(tmp_path: Path) -> None:
    a_journal(tmp_path)

    with opened_recording() as recording:
        plays(MARBLED, "A1")

        assert recording.path.name == "20260728-210000-abhi-the-nomad-marbled.wav"
        assert recording.path.exists()


def test_a_recording_follows_its_journal_into_a_new_file(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    with opened_recording() as recording:
        plays(UNTOLD, "A1")

        assert recording.path.name == "20260728-210200-sault-untold.wav"
        assert recording.path.exists()


def test_a_closed_recording_is_still_renamed_with_its_journal(tmp_path: Path) -> None:
    a_journal(tmp_path)
    with opened_recording() as recording:
        pass

    plays(MARBLED, "A1")

    assert recording.path.name == "20260728-210000-abhi-the-nomad-marbled.wav"
    assert recording.path.exists()


def test_a_closed_recording_stays_with_its_journal_on_a_split(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    with opened_recording() as recording:
        pass

    plays(UNTOLD, "A1")

    assert recording.path.name == "20260728-210000-abhi-the-nomad-marbled.wav"


def test_a_split_records_where_the_moved_recording_began(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)

    with opened_recording() as recording:
        recording.first_block()
        plays(UNTOLD, "A1")
    journal.close()

    (continued,) = of_kind(
        tmp_path / "20260728-210200-sault-untold.jsonl", "wav.continued"
    )
    assert continued["first_block_t"] == recording.first_block_t


def test_a_second_recording_in_one_journal_is_numbered(tmp_path: Path) -> None:
    a_journal(tmp_path)
    with opened_recording():
        pass

    with opened_recording() as second:
        assert second.path.name == "20260728-210000.2.wav"


def test_no_recording_is_opened_while_no_journal_files_are_written() -> None:
    journal.configure()

    assert journal.open_recording() is None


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
    unsluggable_release = Release(
        discogs_id=7, title="…", artist="—", tracks=(Track("A1", "x", 1),)
    )
    plays(unsluggable_release, "A1")

    assert journal_names(tmp_path) == ["20260728-210000-release-7.jsonl"]


async def test_a_whole_record_replays_into_one_journal(tmp_path: Path) -> None:
    from now_spinning import example
    from now_spinning.example.replay import CapturingSink, drive
    from tests.paths import EXAMPLES

    loaded_example = example.load(EXAMPLES / "ghibli" / "data.jsonl")
    a_journal(tmp_path)
    await drive(loaded_example, CapturingSink)
    journal.close()

    (name,) = journal_names(tmp_path)
    assert name.startswith("20260728-210000-")
    written_kinds = kinds(tmp_path / name)
    assert written_kinds.count("journal.held") == 4
    assert written_kinds.count("journal.split") == 0
    assert "identify.accepted" in written_kinds


def test_a_write_that_fails_ends_the_file_and_is_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")

    with caplog.at_level(logging.ERROR, logger="now_spinning"):
        with no_space():
            journal.write(entries.GapHeld())
            journal.write(entries.GapHeld())
        journal.write(entries.GapHeld())

    [message] = caplog.messages
    assert message.startswith("Cannot write the journal")
    assert journal.path() is None
    assert journal.snapshot() is None
    assert journal.open_recording() is None
    [path] = tmp_path.glob("*.jsonl")
    assert "gap.held" not in kinds(path)


def test_the_next_split_after_a_failed_write_opens_a_file_with_its_own_drop(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    [failed] = tmp_path.glob("*.jsonl")
    with no_space():
        journal.write(entries.SourceExhausted())
    journal.playback_ended(played=True)

    journal.playback_began()
    journal.write(entries.GapHeld())
    journal.identified(named_release(LONG_SIDE, "A1"))

    path = journal.path()
    assert path is not None
    assert kinds(path)[:3] == ["process.started", "journal.held", "gap.held"]
    assert previous_of(path) == failed.name


def test_a_split_that_cannot_open_its_file_goes_on_and_the_next_one_recovers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    journal.playback_ended(played=True)
    [left] = tmp_path.glob("*.jsonl")

    with unwritable(tmp_path), caplog.at_level(logging.ERROR, logger="now_spinning"):
        plays(LONG_SIDE, "A1")
        path_after_the_failed_split = journal.path()
        journal.playback_ended(played=True)
        journal.playback_began()
        journal.unidentified()
        journal.playback_ended(played=True)
    plays(MARBLED, "A1")

    path = journal.path()
    assert path_after_the_failed_split is None
    assert len(caplog.messages) == 1
    assert path is not None
    assert previous_of(path) == left.name
    assert sorted(tmp_path.glob("*.jsonl")) == sorted([left, path])


def test_a_failure_after_a_recovery_is_logged_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    with caplog.at_level(logging.ERROR, logger="now_spinning"):
        with no_space():
            journal.write(entries.GapHeld())
        plays(LONG_SIDE, "A1")

        with no_space():
            journal.write(entries.GapHeld())

    assert len(caplog.messages) == 2


@pytest.mark.parametrize("sides_before", [0, 1])
def test_a_process_starts_without_a_file_it_cannot_open_and_opens_one_at_the_next_side(
    tmp_path: Path, sides_before: int
) -> None:
    with unwritable(tmp_path):
        a_journal(tmp_path)
        for _ in range(sides_before):
            plays(MARBLED, "A1")
            journal.playback_ended(played=True)
    path_at_start = journal.path()

    plays(MARBLED, "B1")

    path = journal.path()
    assert path_at_start is None
    assert path is not None
    assert list(tmp_path.glob("*.jsonl")) == [path]
    assert previous_of(path) is None


def test_a_directory_that_cannot_be_read_leaves_the_process_starting(
    tmp_path: Path,
) -> None:
    with unwritable(tmp_path, mode=0):
        a_journal(tmp_path)

    assert journal.path() is None


def test_a_journal_that_cannot_be_written_still_stops(tmp_path: Path) -> None:
    a_journal(tmp_path)

    with no_space():
        journal.stop("crashed", error="RuntimeError('boom')")

    assert journal.path() is None


def test_a_recording_outlives_its_journal_and_moves_to_the_next(
    tmp_path: Path,
) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")
    with opened_recording() as recording:
        began_as = recording.path
        with no_space():
            journal.write(entries.GapHeld())
        journal.playback_ended(played=True)
        path_while_failed = recording.path

        plays(LONG_SIDE, "A1")

        path = journal.path()
        assert path is not None
        assert path_while_failed == began_as
        assert recording.path == path.with_suffix(".wav")


@contextmanager
def no_space() -> Generator[None]:
    """Every write to a file past its current size fails, as on a full card."""
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    ignored = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, limits[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        signal.signal(signal.SIGXFSZ, ignored)


@contextmanager
def unwritable(directory: Path, *, mode: int = 0o500) -> Generator[None]:
    directory.chmod(mode)
    try:
        yield
    finally:
        directory.chmod(0o700)


def previous_of(path: Path) -> str | None:
    header = json.loads(path.read_text().splitlines()[0])
    return header.get("previous")


def kinds(path: Path) -> list[str]:
    return [json.loads(line)["kind"] for line in path.read_text().splitlines()]


def test_stop_ends_the_journal_with_why(tmp_path: Path) -> None:
    a_journal(tmp_path)
    plays(MARBLED, "A1")

    journal.stop("crashed", error="RuntimeError('boom')")

    (name,) = journal_names(tmp_path)
    last = json.loads((tmp_path / name).read_text().splitlines()[-1])
    assert (last["kind"], last["reason"], last["error"]) == (
        "process.stopped",
        "crashed",
        "RuntimeError('boom')",
    )


def a_journal(
    directory: Path,
    *,
    keep: int = 50,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    minute_clock = _MinuteClock()
    journal.start(
        directory,
        minute_clock.started_at,
        keep=keep,
        version="0.1.0",
        config=Config().dump(),
        clock=clock,
        wall_clock=minute_clock.wall_clock,
        monotonic=minute_clock.monotonic,
    )


class _MinuteClock:
    """Each reading of the wall clock is a minute on from the last, and the
    monotonic clock keeps pace with it."""

    def __init__(self) -> None:
        self.started_at = datetime(2026, 7, 28, 21, 0, 0, tzinfo=UTC)
        self._minutes = 0

    def wall_clock(self) -> datetime:
        self._minutes += 1
        return self.started_at + timedelta(minutes=self._minutes)

    def monotonic(self) -> float:
        return self._minutes * 60.0


@contextmanager
def opened_recording() -> Generator[journal.Recording]:
    recording = journal.open_recording()
    assert recording is not None
    with closing(recording):
        yield recording


def journal_names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.glob("*.jsonl"))


def plays(release: Release, position: str) -> None:
    journal.playback_began()
    journal.identified(named_release(release, position))


def named_release(release: Release, position: str) -> journal.NamedRelease:
    return journal.NamedRelease(
        release_id=release.discogs_id,
        artist=release.artist,
        title=release.title,
        side=track(release, position).side,
        track_index=track(release, position).index,
    )


def track(release: Release, position: str) -> Track:
    return next(track for track in release.tracks if track.position == position)
