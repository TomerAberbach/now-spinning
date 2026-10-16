import pytest

from now_spinning.collection.release import Personnel
from now_spinning.facts.played import (
    longest_side,
    longest_track,
    one_writer,
    shared_title,
    side_scoped_player,
    uncredited,
)
from tests.facts.contexts import fact_context
from tests.facts.releases import filler, release


def test_the_longest_side_in_the_collection_is_named() -> None:
    this_release = release(tracks=[("A1", "Long one", 600), ("B1", "Short one", 300)])
    releases = [this_release, *filler(A_COLLECTION, seconds=240)]

    text = longest_side(fact_context(this_release, "A", releases))

    assert text == "You just heard the longest side in the collection"


def test_a_side_tied_for_the_longest_makes_no_claim_to_it() -> None:
    this_release = release(1, tracks=[("A1", "Long one", 600)])
    tied_release = release(2, tracks=[("A1", "Just as long", 600)])
    releases = [this_release, tied_release, *filler(A_COLLECTION)]

    assert longest_side(fact_context(this_release, "A", releases)) is None


def test_a_collection_too_small_for_a_superlative_makes_none() -> None:
    this_release = release(tracks=[("A1", "Long one", 600)])

    assert (
        longest_side(fact_context(this_release, "A", [this_release, *filler(3)]))
        is None
    )


def test_a_side_with_one_undurationed_track_is_not_measured() -> None:
    this_release = release(tracks=[("A1", "Long one", 600), ("A2", "Unknown", None)])
    releases = [this_release, *filler(A_COLLECTION)]

    assert longest_side(fact_context(this_release, "A", releases)) is None


def test_an_untimed_side_elsewhere_may_be_longer() -> None:
    this_release = release(1, tracks=[("A1", "Long one", 600)])
    untimed_release = release(2, tracks=[("A1", "Timed", 60), ("A2", "Untimed", None)])
    releases = [this_release, untimed_release, *filler(A_COLLECTION)]

    assert longest_side(fact_context(this_release, "A", releases)) is None


def test_another_pressing_of_the_master_does_not_tie_its_sides() -> None:
    this_release = release(1, master_id=9, tracks=[("A1", "Long one", 600)])
    pressing = release(2, master_id=9, tracks=[("A1", "Long one", 600)])
    releases = [this_release, pressing, *filler(A_COLLECTION)]

    text = longest_side(fact_context(this_release, "A", releases))

    assert text == "You just heard the longest side in the collection"


def test_the_longest_track_in_the_collection_is_named_with_its_length() -> None:
    this_release = release(tracks=[("A1", "Sister Ray", 17 * 60 + 29)])
    releases = [this_release, *filler(A_COLLECTION, seconds=240)]

    text = longest_track(fact_context(this_release, "A", releases))

    assert text == '"Sister Ray" is the longest track in the collection, at 17:29'


def test_the_longest_track_being_on_a_later_side_is_not_this_side_s_claim() -> None:
    this_release = release(tracks=[("A1", "Short one", 300), ("B1", "Long one", 1020)])
    releases = [this_release, *filler(A_COLLECTION)]

    assert longest_track(fact_context(this_release, "A", releases)) is None


def test_an_untimed_track_elsewhere_may_be_longer() -> None:
    this_release = release(1, tracks=[("A1", "Sister Ray", 17 * 60 + 29)])
    untimed_release = release(2, tracks=[("A1", "Untimed", None)])
    releases = [this_release, untimed_release, *filler(A_COLLECTION)]

    assert longest_track(fact_context(this_release, "A", releases)) is None


def test_a_track_on_another_record_names_the_record_it_is_also_on() -> None:
    this_release = release(1, tracks=[("A1", "Caravan Nights", 300)])
    other_release = release(
        2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)]
    )

    text = shared_title(fact_context(this_release, "A", [this_release, other_release]))

    assert text == '"Caravan Nights" is also on Ellington\'s "Record 2"'


def test_another_pressing_of_the_master_is_not_another_record() -> None:
    this_release = release(1, master_id=9, tracks=[("A1", "Caravan Nights", 300)])
    pressing = release(2, master_id=9, tracks=[("A1", "Caravan Nights", 300)])

    assert (
        shared_title(fact_context(this_release, "A", [this_release, pressing])) is None
    )


def test_a_compilation_is_named_by_its_title_alone() -> None:
    this_release = release(1, tracks=[("A1", "Caravan Nights", 300)])
    compilation = release(
        2,
        artist="Various",
        title="Jazz Classics",
        tracks=[("A1", "Caravan Nights", 320)],
    )

    text = shared_title(fact_context(this_release, "A", [this_release, compilation]))

    assert text == '"Caravan Nights" is also on "Jazz Classics"'


def test_a_title_naming_a_track_s_job_is_not_a_title_two_records_share() -> None:
    this_release = release(1, tracks=[("A1", "The End", 300)])
    other_release = release(2, artist="Ellington", tracks=[("A1", "The End", 320)])

    assert (
        shared_title(fact_context(this_release, "A", [this_release, other_release]))
        is None
    )


def test_a_track_on_no_other_record_says_nothing() -> None:
    this_release = release(tracks=[("A1", "Caravan Nights", 300)])

    assert (
        shared_title(
            fact_context(this_release, "A", [this_release, *filler(A_COLLECTION)])
        )
        is None
    )


A_COLLECTION = 24


def test_one_person_writing_the_whole_side_is_named() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        personnel={"A1": [wrote("George Harrison")], "A2": [wrote("George Harrison")]},
    )

    assert one_writer(fact_context(this_release, "A")) == (
        "George Harrison wrote every track on that side"
    )


def test_a_side_two_people_wrote_between_them_names_neither() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        personnel={"A1": [wrote("Lennon")], "A2": [wrote("McCartney")]},
    )

    assert one_writer(fact_context(this_release, "A")) is None


def test_a_writing_partnership_credited_throughout_names_neither_half() -> None:
    both = [wrote("Lennon"), wrote("McCartney")]
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        personnel={"A1": both, "A2": both},
    )

    assert one_writer(fact_context(this_release, "A")) is None


def wrote(name: str) -> Personnel:
    return Personnel(name=name, role="Written-By")


def test_a_player_on_this_side_and_no_other_is_named() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("B1", "Two", 200)],
        personnel={
            "A1": [played("Alan Civil", "French Horn")],
            "B1": [played("Paul McCartney", "Bass")],
        },
    )

    assert side_scoped_player(fact_context(this_release, "A")) == (
        "Only that side credits Alan Civil"
    )


def test_a_player_on_every_side_is_the_band_rather_than_a_guest() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("B1", "Two", 200)],
        personnel={
            "A1": [played("Paul McCartney", "Bass")],
            "B1": [played("Paul McCartney", "Bass")],
        },
    )

    assert side_scoped_player(fact_context(this_release, "A")) is None


def test_a_player_the_sleeve_does_not_name_is_the_fact_worth_telling() -> None:
    this_release = release(
        tracks=[("A1", "Maxwell's Silver Hammer", 200)],
        personnel={"A1": [played("George Martin", "Organ", uncredited=True)]},
    )

    assert uncredited(fact_context(this_release, "A")) == (
        'George Martin plays organ on "Maxwell\'s Silver Hammer", '
        "uncredited on the sleeve"
    )


@pytest.mark.parametrize(
    ("role", "played_or_sung"),
    [
        ("Backing Vocals", "sings"),
        ("lead vocals", "sings"),
        ("Yangqin", "plays yangqin"),
    ],
)
def test_an_uncredited_role_says_what_was_played_or_sung(
    role: str, played_or_sung: str
) -> None:
    this_release = release(
        tracks=[("A1", "One", 200)],
        personnel={"A1": [played("Linda McCartney", role, uncredited=True)]},
    )

    assert uncredited(fact_context(this_release, "A")) == (
        f'Linda McCartney {played_or_sung} on "One", uncredited on the sleeve'
    )


@pytest.mark.parametrize(
    "role",
    [
        "Arranged By",
        "Producer",
        "Graphic Design",
        "Leader",
        "Orchestra",
        "orchestra",
        "Rap",
        "Whistling",
        "Kazoo Wrangler",
    ],
)
def test_an_uncredited_role_that_is_neither_played_nor_sung_is_not_told(
    role: str,
) -> None:
    this_release = release(
        tracks=[("A1", "One", 200)],
        personnel={"A1": [played("George Martin", role, uncredited=True)]},
    )

    assert uncredited(fact_context(this_release, "A")) is None


def test_a_player_the_sleeve_names_is_not_an_uncredited_one() -> None:
    this_release = release(
        tracks=[("A1", "One", 200)],
        personnel={"A1": [played("George Martin", "Organ")]},
    )

    assert uncredited(fact_context(this_release, "A")) is None


def played(name: str, instrument: str, *, uncredited: bool = False) -> Personnel:
    return Personnel(name=name, role=instrument, uncredited=uncredited)
