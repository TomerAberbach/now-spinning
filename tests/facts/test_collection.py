from now_spinning.facts import FactContext
from now_spinning.facts.collection import (
    arrived_together,
    artist_depth,
    oldest,
    style_isolate,
)
from tests.facts.releases import filler, release

A_SHELF = 24


def test_a_style_nothing_else_here_carries_is_named() -> None:
    here = release(1, styles=["Modal"])
    shelf = [here, *filler(A_SHELF)]

    assert (
        style_isolate(FactContext(here, "A", shelf))
        == "The only Modal record on the shelf"
    )


def test_a_style_another_record_shares_is_not_the_only_one() -> None:
    here = release(1, styles=["Modal"])
    shelf = [here, release(2, styles=["Modal"]), *filler(A_SHELF)]

    assert style_isolate(FactContext(here, "A", shelf)) is None


def test_a_shelf_too_small_to_rank_ranks_nothing() -> None:
    here = release(1, styles=["Modal"])

    assert style_isolate(FactContext(here, "A", [here, *filler(4)])) is None


def test_the_oldest_recording_is_named_with_its_margin() -> None:
    here = release(1, original_year=1956)
    shelf = [here, release(2, original_year=1963), *filler(A_SHELF)]

    assert oldest(FactContext(here, "A", shelf)) == (
        "The oldest recording on the shelf, by 7 years"
    )


def test_a_recording_a_year_older_than_the_next_is_not_clearly_the_oldest() -> None:
    here = release(1, original_year=1962)
    shelf = [here, release(2, original_year=1963), *filler(A_SHELF)]

    assert oldest(FactContext(here, "A", shelf)) is None


def test_a_reissue_is_dated_by_the_recording_and_not_by_the_pressing() -> None:
    here = release(1, year=2023, original_year=1956)
    shelf = [here, release(2, year=1970, original_year=1970), *filler(A_SHELF)]

    assert oldest(FactContext(here, "A", shelf)) is not None


def test_a_shelf_holding_several_records_by_the_act_counts_them() -> None:
    here = release(1, artist="The Beatles")
    shelf = [here, release(2, artist="The Beatles"), release(3, artist="The Beatles")]

    assert artist_depth(FactContext(here, "A", shelf)) == (
        "One of 3 The Beatles records on this shelf"
    )


def test_a_shelf_holding_two_records_by_the_act_says_nothing() -> None:
    here = release(1, artist="The Beatles")
    shelf = [here, release(2, artist="The Beatles")]

    assert artist_depth(FactContext(here, "A", shelf)) is None


def test_the_one_record_bought_the_same_week_is_named() -> None:
    here = release(1, added="2019-03-01T12:00:00+00:00")
    other = release(
        2, artist="Björk", title="Homogenic", added="2019-03-04T12:00:00+00:00"
    )

    assert arrived_together(FactContext(here, "A", [here, other])) == (
        'Arrived the same week as Björk\'s "Homogenic"'
    )


def test_a_record_bought_in_a_batch_names_none_of_the_batch() -> None:
    here = release(1, added="2019-03-01T12:00:00+00:00")
    shelf = [
        here,
        release(2, added="2019-03-02T12:00:00+00:00"),
        release(3, added="2019-03-03T12:00:00+00:00"),
    ]

    assert arrived_together(FactContext(here, "A", shelf)) is None
