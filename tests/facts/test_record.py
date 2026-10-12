from now_spinning.collection.places import Geography, Place
from now_spinning.collection.release import Company
from now_spinning.facts.record import (
    plant,
    plant_distance,
    released_then_pressed,
    same_plant,
    same_studio,
    studio,
)
from tests.facts.contexts import fact_context
from tests.facts.releases import release


def test_a_reissue_names_both_years() -> None:
    this_release = release(year=2023, original_year=1956)

    text = released_then_pressed(fact_context(this_release, "A"))

    assert text == "First released in 1956, pressed in 2023"


def test_an_original_pressing_names_neither() -> None:
    this_release = release(year=1956, original_year=1956)

    assert released_then_pressed(fact_context(this_release, "A")) is None


def test_a_pressing_with_no_first_release_year_names_neither() -> None:
    this_release = release(year=2023)

    assert released_then_pressed(fact_context(this_release, "A")) is None


def test_the_plant_that_pressed_the_copy_is_named() -> None:
    this_release = release(companies=[URP])

    assert plant(fact_context(this_release, "A")) == "Pressed at United Record Pressing"


def test_a_record_naming_two_plants_names_neither_as_the_plant() -> None:
    this_release = release(companies=[URP, GZ])

    assert plant(fact_context(this_release, "A")) is None


def test_the_studio_the_record_was_made_in_is_named() -> None:
    this_release = release(companies=[SOUND_CITY])

    assert studio(fact_context(this_release, "A")) == "Recorded at Sound City"


def test_one_other_record_out_of_the_same_plant_is_named() -> None:
    this_release = release(1, companies=[URP])
    other_release = release(
        2, artist="Wilco", title="Yankee Hotel Foxtrot", companies=[URP]
    )

    text = same_plant(fact_context(this_release, "A", [this_release, other_release]))

    assert text == 'Pressed at the same plant as Wilco\'s "Yankee Hotel Foxtrot"'


def test_an_act_whose_name_ends_in_s_takes_an_apostrophe_alone() -> None:
    this_release = release(1, companies=[URP])
    other_release = release(
        2, artist="Sammy Rae & The Friends", title="Something", companies=[URP]
    )

    text = same_plant(fact_context(this_release, "A", [this_release, other_release]))

    assert text == 'Pressed at the same plant as Sammy Rae & The Friends\' "Something"'


def test_two_other_records_out_of_the_same_plant_name_neither() -> None:
    this_release = release(1, companies=[URP])
    releases = [this_release, release(2, companies=[URP]), release(3, companies=[URP])]

    assert same_plant(fact_context(this_release, "A", releases)) is None


def test_a_studio_shared_with_one_record_counts_though_others_were_used() -> None:
    this_release = release(1, companies=[SOUND_CITY, THE_BUNKER])
    other_release = release(2, artist="Couch", title="Gravy", companies=[THE_BUNKER])

    text = same_studio(fact_context(this_release, "A", [this_release, other_release]))

    assert text == 'Recorded where Couch\'s "Gravy" was'


URP = Company(discogs_id=7, name="United Record Pressing", role="Pressed By")
GZ = Company(discogs_id=8, name="GZ Media", role="Pressed By")
SOUND_CITY = Company(discogs_id=9, name="Sound City", role="Recorded At")
THE_BUNKER = Company(discogs_id=10, name="The Bunker", role="Recorded At")


def test_a_record_sharing_a_plant_with_nothing_here_says_nothing() -> None:
    this_release = release(1, companies=[URP])
    other_release = release(2, companies=[GZ])

    assert (
        same_plant(fact_context(this_release, "A", [this_release, other_release]))
        is None
    )


def test_a_plant_that_has_been_placed_is_named_with_the_distance() -> None:
    this_release = release(companies=[RECORD_INDUSTRY])

    text = plant_distance(
        fact_context(this_release, "A", geography=Geography({11: HAARLEM}, AMSTERDAM))
    )

    assert text == "Pressed at Record Industry, 11 miles from here"


HAARLEM = Place(latitude=52.3874, longitude=4.6462)


def test_a_plant_with_nowhere_to_measure_from_names_no_distance() -> None:
    this_release = release(companies=[RECORD_INDUSTRY])

    context = fact_context(this_release, "A")

    assert plant_distance(context) is None
    assert plant(context) == "Pressed at Record Industry"


def test_a_plant_nothing_could_place_names_no_distance() -> None:
    this_release = release(companies=[RECORD_INDUSTRY])

    context = fact_context(this_release, "A", geography=Geography({}, AMSTERDAM))

    assert plant_distance(context) is None
    assert plant(context) == "Pressed at Record Industry"


AMSTERDAM = Place(latitude=52.3676, longitude=4.9041)
RECORD_INDUSTRY = Company(discogs_id=11, name="Record Industry", role="Pressed By")
