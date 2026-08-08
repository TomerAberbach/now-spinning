"""Facts about the side that just played: what fires, and what stays quiet."""

from now_spinning.facts import Context
from now_spinning.facts.played import longest_side, longest_track, shared_title
from tests.facts.shelf import filler, release

# What a superlative about the shelf needs before it means anything.
BIG_ENOUGH = 12


# -- the shelf's longest side -------------------------------------------------


def test_the_longest_side_on_the_shelf_is_named() -> None:
    here = release(tracks=[("A1", "Long one", 600), ("B1", "Short one", 300)])
    shelf = [here, *filler(BIG_ENOUGH, seconds=240)]

    said = longest_side(Context(here, "A", shelf))

    assert said == "You just heard the longest side on the shelf"


def test_a_side_tied_for_the_longest_makes_no_claim_to_it() -> None:
    here = release(1, tracks=[("A1", "Long one", 600)])
    tied = release(2, tracks=[("A1", "Just as long", 600)])
    shelf = [here, tied, *filler(BIG_ENOUGH)]

    assert longest_side(Context(here, "A", shelf)) is None


def test_a_shelf_too_small_for_a_superlative_makes_none() -> None:
    here = release(tracks=[("A1", "Long one", 600)])

    assert longest_side(Context(here, "A", [here, *filler(3)])) is None


def test_a_side_with_one_undurationed_track_is_not_measured() -> None:
    here = release(tracks=[("A1", "Long one", 600), ("A2", "Unknown", None)])
    shelf = [here, *filler(BIG_ENOUGH)]

    assert longest_side(Context(here, "A", shelf)) is None


# -- the shelf's longest track ------------------------------------------------


def test_the_longest_track_on_the_shelf_is_named_with_its_length() -> None:
    here = release(tracks=[("A1", "Sister Ray", 17 * 60 + 29)])
    shelf = [here, *filler(BIG_ENOUGH, seconds=240)]

    said = longest_track(Context(here, "A", shelf))

    assert said == '"Sister Ray" is the longest track on the shelf, at 17:29'


def test_the_longest_track_being_on_a_later_side_is_not_this_side_s_claim() -> None:
    here = release(tracks=[("A1", "Short one", 300), ("B1", "Long one", 1020)])
    shelf = [here, *filler(BIG_ENOUGH)]

    assert longest_track(Context(here, "A", shelf)) is None


# -- a song that is on another record too -------------------------------------


def test_a_song_on_another_record_names_the_record_it_is_also_on() -> None:
    here = release(1, tracks=[("A1", "Caravan Nights", 300)])
    other = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])

    said = shared_title(Context(here, "A", [here, other]))

    assert said == '"Caravan Nights" is also on Ellington\'s "Record 2"'


def test_a_title_naming_a_track_s_job_is_not_a_song_two_records_share() -> None:
    here = release(1, tracks=[("A1", "The End", 300)])
    other = release(2, artist="Ellington", tracks=[("A1", "The End", 320)])

    assert shared_title(Context(here, "A", [here, other])) is None


def test_a_song_on_no_other_record_says_nothing() -> None:
    here = release(tracks=[("A1", "Caravan Nights", 300)])

    assert shared_title(Context(here, "A", [here, *filler(BIG_ENOUGH)])) is None
