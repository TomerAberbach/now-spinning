from now_spinning.facts.collection import (
    arrived_together,
    artist_depth,
    earliest_release,
    style_isolate,
)
from tests.facts.contexts import fact_context
from tests.facts.releases import filler, release


def test_a_style_nothing_else_here_carries_is_named() -> None:
    this_release = release(1, styles=["Modal"])
    releases = [this_release, *filler(A_COLLECTION)]

    assert (
        style_isolate(fact_context(this_release, "A", releases))
        == "The only Modal record in the collection"
    )


def test_a_style_another_record_shares_is_not_the_only_one() -> None:
    this_release = release(1, styles=["Modal"])
    releases = [this_release, release(2, styles=["Modal"]), *filler(A_COLLECTION)]

    assert style_isolate(fact_context(this_release, "A", releases)) is None


def test_another_pressing_of_the_record_leaves_its_style_its_own() -> None:
    this_release = release(1, styles=["Modal"], master_id=7)
    releases = [
        this_release,
        release(2, styles=["Modal"], master_id=7),
        *filler(A_COLLECTION),
    ]

    assert (
        style_isolate(fact_context(this_release, "A", releases))
        == "The only Modal record in the collection"
    )


def test_a_collection_too_small_to_rank_ranks_nothing() -> None:
    this_release = release(1, styles=["Modal"])

    assert (
        style_isolate(fact_context(this_release, "A", [this_release, *filler(4)]))
        is None
    )


def test_the_earliest_release_is_named_with_its_margin() -> None:
    this_release = release(1, original_year=1956)
    releases = [this_release, release(2, original_year=1963), *filler(A_COLLECTION)]

    assert earliest_release(fact_context(this_release, "A", releases)) == (
        "First released 7 years before anything else in the collection"
    )


def test_a_release_a_year_before_the_next_is_not_clearly_the_earliest() -> None:
    this_release = release(1, original_year=1962)
    releases = [this_release, release(2, original_year=1963), *filler(A_COLLECTION)]

    assert earliest_release(fact_context(this_release, "A", releases)) is None


def test_a_reissue_is_dated_by_its_first_release_and_not_by_the_pressing() -> None:
    this_release = release(1, year=2023, original_year=1956)
    releases = [
        this_release,
        release(2, year=1970, original_year=1970),
        *filler(A_COLLECTION),
    ]

    assert earliest_release(fact_context(this_release, "A", releases)) is not None


def test_an_undated_release_elsewhere_may_be_older() -> None:
    this_release = release(1, original_year=1956)
    releases = [this_release, release(2, year=2015), *filler(A_COLLECTION)]

    assert earliest_release(fact_context(this_release, "A", releases)) is None


A_COLLECTION = 24


def test_a_collection_holding_several_records_by_the_act_counts_them() -> None:
    this_release = release(1, artist="The Beatles")
    releases = [
        this_release,
        release(2, artist="The Beatles"),
        release(3, artist="The Beatles"),
    ]

    assert artist_depth(fact_context(this_release, "A", releases)) == (
        "One of 3 The Beatles records in the collection"
    )


def test_a_collection_holding_two_records_by_the_act_says_nothing() -> None:
    this_release = release(1, artist="The Beatles")
    releases = [this_release, release(2, artist="The Beatles")]

    assert artist_depth(fact_context(this_release, "A", releases)) is None


def test_another_pressing_of_the_record_is_not_another_record_by_the_act() -> None:
    this_release = release(1, artist="The Beatles", master_id=7)
    releases = [
        this_release,
        release(2, artist="The Beatles", master_id=7),
        release(3, artist="The Beatles"),
    ]

    assert artist_depth(fact_context(this_release, "A", releases)) is None


def test_compilations_are_not_records_by_one_act() -> None:
    this_release = release(1, artist="Various")
    releases = [
        this_release,
        release(2, artist="Various"),
        release(3, artist="Various"),
    ]

    assert artist_depth(fact_context(this_release, "A", releases)) is None


def test_the_one_record_bought_the_same_week_is_named() -> None:
    this_release = release(1, added="2019-03-01T12:00:00+00:00")
    other_release = release(
        2, artist="Björk", title="Homogenic", added="2019-03-04T12:00:00+00:00"
    )

    assert arrived_together(
        fact_context(this_release, "A", [this_release, other_release])
    ) == ('Arrived within a week of Björk\'s "Homogenic"')


def test_a_record_bought_in_a_batch_names_none_of_the_batch() -> None:
    this_release = release(1, added="2019-03-01T12:00:00+00:00")
    releases = [
        this_release,
        release(2, added="2019-03-02T12:00:00+00:00"),
        release(3, added="2019-03-03T12:00:00+00:00"),
    ]

    assert arrived_together(fact_context(this_release, "A", releases)) is None
