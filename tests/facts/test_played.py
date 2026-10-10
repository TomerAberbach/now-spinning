from now_spinning.collection.release import Credit
from now_spinning.facts import FactContext
from now_spinning.facts.played import (
    longest_side,
    longest_track,
    one_writer,
    shared_title,
    side_scoped_player,
    uncredited,
)
from tests.facts.releases import filler, release


def test_the_longest_side_in_the_collection_is_named() -> None:
    this_release = release(tracks=[("A1", "Long one", 600), ("B1", "Short one", 300)])
    releases = [this_release, *filler(A_COLLECTION, seconds=240)]

    text = longest_side(FactContext(this_release, "A", releases))

    assert text == "You just heard the longest side in the collection"


def test_a_side_tied_for_the_longest_makes_no_claim_to_it() -> None:
    this_release = release(1, tracks=[("A1", "Long one", 600)])
    tied_release = release(2, tracks=[("A1", "Just as long", 600)])
    releases = [this_release, tied_release, *filler(A_COLLECTION)]

    assert longest_side(FactContext(this_release, "A", releases)) is None


def test_a_collection_too_small_for_a_superlative_makes_none() -> None:
    this_release = release(tracks=[("A1", "Long one", 600)])

    assert (
        longest_side(FactContext(this_release, "A", [this_release, *filler(3)])) is None
    )


def test_a_side_with_one_undurationed_track_is_not_measured() -> None:
    this_release = release(tracks=[("A1", "Long one", 600), ("A2", "Unknown", None)])
    releases = [this_release, *filler(A_COLLECTION)]

    assert longest_side(FactContext(this_release, "A", releases)) is None


def test_the_longest_track_in_the_collection_is_named_with_its_length() -> None:
    this_release = release(tracks=[("A1", "Sister Ray", 17 * 60 + 29)])
    releases = [this_release, *filler(A_COLLECTION, seconds=240)]

    text = longest_track(FactContext(this_release, "A", releases))

    assert text == '"Sister Ray" is the longest track in the collection, at 17:29'


def test_the_longest_track_being_on_a_later_side_is_not_this_side_s_claim() -> None:
    this_release = release(tracks=[("A1", "Short one", 300), ("B1", "Long one", 1020)])
    releases = [this_release, *filler(A_COLLECTION)]

    assert longest_track(FactContext(this_release, "A", releases)) is None


def test_a_song_on_another_record_names_the_record_it_is_also_on() -> None:
    this_release = release(1, tracks=[("A1", "Caravan Nights", 300)])
    other_release = release(
        2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)]
    )

    text = shared_title(FactContext(this_release, "A", [this_release, other_release]))

    assert text == '"Caravan Nights" is also on Ellington\'s "Record 2"'


def test_a_title_naming_a_track_s_job_is_not_a_song_two_records_share() -> None:
    this_release = release(1, tracks=[("A1", "The End", 300)])
    other_release = release(2, artist="Ellington", tracks=[("A1", "The End", 320)])

    assert (
        shared_title(FactContext(this_release, "A", [this_release, other_release]))
        is None
    )


def test_a_song_on_no_other_record_says_nothing() -> None:
    this_release = release(tracks=[("A1", "Caravan Nights", 300)])

    assert (
        shared_title(
            FactContext(this_release, "A", [this_release, *filler(A_COLLECTION)])
        )
        is None
    )


A_COLLECTION = 24


def test_one_person_writing_the_whole_side_is_named() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        credits={"A1": [wrote("George Harrison")], "A2": [wrote("George Harrison")]},
    )

    assert one_writer(FactContext(this_release, "A")) == (
        "George Harrison wrote every track on that side"
    )


def test_a_side_two_people_wrote_between_them_names_neither() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        credits={"A1": [wrote("Lennon")], "A2": [wrote("McCartney")]},
    )

    assert one_writer(FactContext(this_release, "A")) is None


def test_a_writing_partnership_credited_throughout_names_neither_half() -> None:
    both = [wrote("Lennon"), wrote("McCartney")]
    this_release = release(
        tracks=[("A1", "One", 200), ("A2", "Two", 200)],
        credits={"A1": both, "A2": both},
    )

    assert one_writer(FactContext(this_release, "A")) is None


def wrote(name: str) -> Credit:
    return Credit(name=name, role="Written-By")


def test_a_player_on_this_side_and_no_other_is_named() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("B1", "Two", 200)],
        credits={
            "A1": [played("Alan Civil", "French Horn")],
            "B1": [played("Paul McCartney", "Bass")],
        },
    )

    assert side_scoped_player(FactContext(this_release, "A")) == (
        "Only that side credits Alan Civil"
    )


def test_a_player_on_every_side_is_the_band_rather_than_a_guest() -> None:
    this_release = release(
        tracks=[("A1", "One", 200), ("B1", "Two", 200)],
        credits={
            "A1": [played("Paul McCartney", "Bass")],
            "B1": [played("Paul McCartney", "Bass")],
        },
    )

    assert side_scoped_player(FactContext(this_release, "A")) is None


def test_a_player_the_sleeve_does_not_name_is_the_fact_worth_telling() -> None:
    this_release = release(
        tracks=[("A1", "Maxwell's Silver Hammer", 200)],
        credits={"A1": [played("George Martin", "Organ", uncredited=True)]},
    )

    assert uncredited(FactContext(this_release, "A")) == (
        'George Martin plays organ on "Maxwell\'s Silver Hammer", '
        "uncredited on the sleeve"
    )


def test_a_player_the_sleeve_names_is_not_an_uncredited_one() -> None:
    this_release = release(
        tracks=[("A1", "One", 200)],
        credits={"A1": [played("George Martin", "Organ")]},
    )

    assert uncredited(FactContext(this_release, "A")) is None


def played(name: str, instrument: str, *, uncredited: bool = False) -> Credit:
    return Credit(name=name, role=instrument, uncredited=uncredited)
