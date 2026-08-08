"""Facts about where and when the record was made."""

from now_spinning.collection.release import Company
from now_spinning.facts import Context
from now_spinning.facts.record import (
    plant,
    recorded_then_pressed,
    same_plant,
    same_studio,
    studio,
)
from tests.facts.shelf import release

URP = Company(discogs_id=7, name="United Record Pressing", role="Pressed By")
GZ = Company(discogs_id=8, name="GZ Media", role="Pressed By")
SOUND_CITY = Company(discogs_id=9, name="Sound City", role="Recorded At")
THE_BUNKER = Company(discogs_id=10, name="The Bunker", role="Recorded At")


# -- when it was made ---------------------------------------------------------


def test_a_reissue_names_both_years() -> None:
    here = release(year=2023, original_year=1956)

    said = recorded_then_pressed(Context(here, "A"))

    assert said == "Recorded in 1956, pressed in 2023"


def test_a_pressing_with_no_recording_year_names_neither() -> None:
    here = release(year=2023)

    assert recorded_then_pressed(Context(here, "A")) is None


# -- where it was made --------------------------------------------------------


def test_the_plant_that_pressed_the_copy_is_named() -> None:
    here = release(companies=[URP])

    assert plant(Context(here, "A")) == "Pressed at United Record Pressing"


def test_a_record_naming_two_plants_names_neither_as_the_plant() -> None:
    """It was pressed at one of them and nothing says which."""
    here = release(companies=[URP, GZ])

    assert plant(Context(here, "A")) is None


def test_the_studio_the_record_was_made_in_is_named() -> None:
    here = release(companies=[SOUND_CITY])

    assert studio(Context(here, "A")) == "Recorded at Sound City"


# -- where else the shelf has been ---------------------------------------------


def test_one_other_record_out_of_the_same_plant_is_named() -> None:
    here = release(1, companies=[URP])
    other = release(2, artist="Wilco", title="Yankee Hotel Foxtrot", companies=[URP])

    said = same_plant(Context(here, "A", [here, other]))

    assert said == 'Pressed at the same plant as Wilco\'s "Yankee Hotel Foxtrot"'


def test_two_other_records_out_of_the_same_plant_name_neither() -> None:
    """Naming the first says nothing about the second."""
    here = release(1, companies=[URP])
    shelf = [here, release(2, companies=[URP]), release(3, companies=[URP])]

    assert same_plant(Context(here, "A", shelf)) is None


def test_a_studio_shared_with_one_record_counts_though_others_were_used() -> None:
    """Which of two studios a record was made in is a question this cannot
    answer. Whether two records passed through the same one is not it."""
    here = release(1, companies=[SOUND_CITY, THE_BUNKER])
    other = release(2, artist="Couch", title="Gravy", companies=[THE_BUNKER])

    said = same_studio(Context(here, "A", [here, other]))

    assert said == 'Recorded where Couch\'s "Gravy"'


def test_a_record_sharing_a_plant_with_nothing_here_says_nothing() -> None:
    here = release(1, companies=[URP])
    other = release(2, companies=[GZ])

    assert same_plant(Context(here, "A", [here, other])) is None
