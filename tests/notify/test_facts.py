"""What a side ending is answered with, and when it is answered at all."""

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.notify.facts import CollectionFactFinder
from tests.facts.shelf import release

HERE = release(1, tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 1049)])
OTHER = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])


async def test_a_side_ending_is_answered_with_a_fact_about_the_record() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await finder.find(HERE.discogs_id, "A")

    assert fact is not None
    assert fact.text == "Side B holds the longest track on the record, at 17:29"


async def test_a_fact_names_the_shape_and_group_that_made_it() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    fact = await finder.find(HERE.discogs_id, "A")

    assert fact is not None
    assert (fact.shape, fact.group) == ("long_track_ahead", "ahead")


async def test_a_record_nothing_identified_is_answered_with_nothing() -> None:
    finder = CollectionFactFinder(InMemoryCollection([HERE, OTHER]))

    assert await finder.find(None, "A") is None


async def test_a_record_the_collection_no_longer_holds_is_answered_with_nothing() -> (
    None
):
    finder = CollectionFactFinder(InMemoryCollection([OTHER]))

    assert await finder.find(HERE.discogs_id, "A") is None


async def test_a_side_ending_no_shape_can_speak_about_is_answered_with_nothing() -> (
    None
):
    quiet = release(3, tracks=[("A1", "Opener", 300)])
    finder = CollectionFactFinder(InMemoryCollection([quiet]))

    assert await finder.find(quiet.discogs_id, "A") is None
