"""Facts about the side ahead, at the moment before someone flips."""

from datetime import UTC, datetime, timedelta

from now_spinning.facts import Context
from now_spinning.facts.ahead import (
    guest_ahead,
    long_track_ahead,
    reprise_ahead,
    shared_title_ahead,
    side_gone_cold,
    side_imbalance,
    side_shape_ahead,
)
from now_spinning.notify.history import History, Played
from tests.facts.shelf import filler, release

# -- a song that comes back ---------------------------------------------------


def test_a_song_returning_on_a_later_side_names_that_side() -> None:
    here = release(
        tracks=[("A1", "Family Business", 300), ("C1", "Family Business", 200)]
    )

    said = reprise_ahead(Context(here, "A"))

    assert said == '"Family Business" comes back on side C'


def test_a_song_repeated_on_the_side_just_played_is_not_still_to_come() -> None:
    here = release(tracks=[("A1", "Overture", 300), ("A2", "Overture", 200)])

    assert reprise_ahead(Context(here, "A")) is None


def test_a_title_naming_a_track_s_job_is_not_a_song_coming_back() -> None:
    here = release(tracks=[("A1", "Intro", 30), ("B1", "Intro", 30)])

    assert reprise_ahead(Context(here, "A")) is None


# -- someone who turns up later -----------------------------------------------


def test_a_guest_credited_only_on_a_later_side_is_named() -> None:
    here = release(
        tracks=[("A1", "Opener", 300), ("B1", "Duet", 300)],
        guests={"B1": ["Nina Simone"]},
    )

    said = guest_ahead(Context(here, "A"))

    assert said == "Nina Simone turns up on side B"


def test_a_guest_already_heard_is_not_someone_who_turns_up() -> None:
    here = release(
        tracks=[("A1", "Opener", 300), ("B1", "Duet", 300)],
        guests={"A1": ["Nina Simone"], "B1": ["Nina Simone"]},
    )

    assert guest_ahead(Context(here, "A")) is None


# -- the record's longest track, still to come --------------------------------


def test_a_long_track_still_to_come_is_named_with_its_side_and_length() -> None:
    here = release(tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 17 * 60 + 29)])

    said = long_track_ahead(Context(here, "A"))

    assert said == "Side B holds the longest track on the record, at 17:29"


def test_a_longest_track_under_the_bar_is_not_worth_its_length() -> None:
    here = release(tracks=[("A1", "Opener", 120), ("B1", "Closer", 200)])

    assert long_track_ahead(Context(here, "A")) is None


def test_two_tracks_tied_for_longest_leave_neither_the_longest() -> None:
    here = release(tracks=[("A1", "Opener", 400), ("B1", "Closer", 400)])

    assert long_track_ahead(Context(here, "A")) is None


# -- how the sides compare ----------------------------------------------------


def test_a_longer_side_ahead_is_named_with_the_difference() -> None:
    here = release(tracks=[("A1", "Short one", 600), ("B1", "Long one", 852)])

    said = side_shape_ahead(Context(here, "A"))

    assert said == "Side B runs 4:12 longer"


def test_a_shorter_side_ahead_is_named_as_shorter() -> None:
    here = release(tracks=[("A1", "Long one", 852), ("B1", "Short one", 600)])

    said = side_shape_ahead(Context(here, "A"))

    assert said == "Side B runs 4:12 shorter"


def test_two_sides_of_much_the_same_length_say_nothing() -> None:
    here = release(tracks=[("A1", "One", 600), ("B1", "Another", 630)])

    assert side_shape_ahead(Context(here, "A")) is None


def test_the_last_side_has_no_side_ahead_of_it() -> None:
    here = release(tracks=[("A1", "One", 600), ("B1", "Another", 900)])

    assert side_shape_ahead(Context(here, "B")) is None


# -- a song still to come that is on another record ---------------------------


def test_a_song_still_to_come_that_is_on_another_record_names_both() -> None:
    here = release(1, tracks=[("A1", "Opener", 300), ("B1", "Caravan Nights", 300)])
    other = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])

    said = shared_title_ahead(Context(here, "A", [here, other]))

    assert said == '"Caravan Nights" is on side B and on Ellington\'s "Record 2"'


def test_a_song_still_to_come_on_no_other_record_says_nothing() -> None:
    here = release(tracks=[("A1", "Opener", 300), ("B1", "Caravan Nights", 300)])

    assert shared_title_ahead(Context(here, "A", [here, *filler(12)])) is None


# -- what the archive knows about the side ahead ---------------------------------

BEGAN = datetime(2024, 3, 1, tzinfo=UTC)
TWO_SIDES = [("A1", "One", 300), ("B1", "Two", 300)]


def watched(**sides: tuple[datetime, ...]) -> History:
    """A history that saw one record play, split by side."""
    every = tuple(sorted(at for moments in sides.values() for at in moments))
    return History(began_at=BEGAN, records={1: Played(at=every, sides=dict(sides))})


def test_a_side_that_has_not_come_round_in_months_says_when_it_last_did() -> None:
    """Never "you have never played it": the archive cannot tell a side it
    did not watch from one that did not play."""
    history = watched(A=(BEGAN + timedelta(days=400),), B=(BEGAN + timedelta(days=10),))

    said = side_gone_cold(Context(release(1, tracks=TWO_SIDES), "A", history=history))

    assert said == "Side B has not come round since March 2024"


def test_a_side_played_last_month_has_not_gone_cold() -> None:
    history = watched(A=(BEGAN + timedelta(days=40),), B=(BEGAN + timedelta(days=20),))

    assert (
        side_gone_cold(Context(release(1, tracks=TWO_SIDES), "A", history=history))
        is None
    )


def test_a_side_played_far_more_than_the_other_names_both_counts() -> None:
    history = watched(
        A=tuple(BEGAN + timedelta(days=n) for n in range(6)),
        B=(BEGAN + timedelta(days=10),),
    )

    said = side_imbalance(Context(release(1, tracks=TWO_SIDES), "A", history=history))

    assert said == "Side A has gone on 6 times to side B's 1 since March 2024"


def test_two_sides_played_about_as_often_say_nothing() -> None:
    history = watched(
        A=(BEGAN, BEGAN + timedelta(days=1)),
        B=(BEGAN + timedelta(days=2),),
    )

    assert (
        side_imbalance(Context(release(1, tracks=TWO_SIDES), "A", history=history))
        is None
    )
