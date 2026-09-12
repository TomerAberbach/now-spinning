"""What a side ending is answered with, and when it is answered at all."""

import json
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import facts, journal
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.notify.facts import CollectionFactFinder
from tests.facts.shelf import release

HERE = release(1, tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 1049)])
OTHER = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])
AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)


async def test_a_side_ending_is_answered_with_a_fact_about_the_record() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await finder.find(HERE.discogs_id, "A", AT)

    assert fact is not None
    assert fact.text == "Side B holds the longest track on the record, at 17:29"


async def test_a_fact_names_the_shape_and_group_that_made_it() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await finder.find(HERE.discogs_id, "A", AT)

    assert fact is not None
    assert (fact.shape, fact.group) == ("long_track_ahead", "ahead")


async def test_the_journal_says_what_the_fact_that_was_told_beat(
    journal_file: Path,
) -> None:
    """The ranking prefers the group used least recently and then the rarest
    shape, and a count of what fired leaves both unanswerable: two facts from
    one group in a row is a rotation that failed only if another group had
    something to say."""
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    await finder.find(HERE.discogs_id, "A", AT)

    journal.close()
    told = next(
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "facts.told"
    )
    assert told["shape"] == "long_track_ahead"
    assert told["passed_over"] and all(
        set(shape) == {"shape", "group"} and shape["shape"] != told["shape"]
        for shape in told["passed_over"]
    )


async def test_a_record_nothing_identified_is_answered_with_nothing() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    assert await finder.find(None, "A", AT) is None


async def test_a_record_the_collection_no_longer_holds_is_answered_with_nothing() -> (
    None
):
    finder = CollectionFactFinder(InMemoryCollection([OTHER]))

    assert await finder.find(HERE.discogs_id, "A", AT) is None


async def test_a_side_ending_no_shape_can_speak_about_is_answered_with_nothing() -> (
    None
):
    quiet = release(3, tracks=[("A1", "Opener", 300)])
    finder = CollectionFactFinder(InMemoryCollection([quiet]))

    assert await finder.find(quiet.discogs_id, "A", AT) is None


async def test_the_journal_says_why_a_side_ending_got_nothing(
    journal_file: Path,
) -> None:
    """Three silences look alike from outside and are different findings: a
    record nothing identified, a record the shelf has not caught up with, and
    a catalog that ran and declined."""
    quiet = release(3, tracks=[("A1", "Opener", 300)])
    finder = CollectionFactFinder(InMemoryCollection([quiet]))

    await finder.find(None, "A", AT)
    await finder.find(HERE.discogs_id, "A", AT)
    await finder.find(quiet.discogs_id, "A", AT)

    journal.close()
    nothing = [
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "facts.nothing"
    ]
    assert [entry["reason"] for entry in nothing] == [
        "unidentified",
        "not_on_shelf",
        "no_shape_fired",
    ]
    assert nothing[2]["shapes"] == len(facts.CATALOG)
