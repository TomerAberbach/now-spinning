from datetime import datetime, timedelta

from now_spinning.facts import FactContext
from now_spinning.facts.ahead import (
    guest_ahead,
    long_track_ahead,
    reprise_ahead,
    shared_title_ahead,
    side_gone_cold,
    side_imbalance,
    side_shape_ahead,
)
from now_spinning.history import History, ReleasePlays
from tests.facts.contexts import BEGAN, LONG_AFTER, fact_context
from tests.facts.releases import filler, release


def test_a_track_returning_on_a_later_side_names_that_side() -> None:
    this_release = release(
        tracks=[("A1", "Family Business", 300), ("C1", "Family Business", 200)]
    )

    text = reprise_ahead(fact_context(this_release, "A"))

    assert text == '"Family Business" comes back on side C'


def test_a_track_repeated_on_the_side_just_played_is_not_still_to_come() -> None:
    this_release = release(tracks=[("A1", "Overture", 300), ("A2", "Overture", 200)])

    assert reprise_ahead(fact_context(this_release, "A")) is None


def test_a_title_naming_a_track_s_job_is_not_a_track_coming_back() -> None:
    this_release = release(tracks=[("A1", "Intro", 30), ("B1", "Intro", 30)])

    assert reprise_ahead(fact_context(this_release, "A")) is None


def test_a_guest_credited_only_on_a_later_side_is_named() -> None:
    this_release = release(
        tracks=[("A1", "Opener", 300), ("B1", "Duet", 300)],
        guests={"B1": ["Nina Simone"]},
    )

    text = guest_ahead(fact_context(this_release, "A"))

    assert text == "Nina Simone turns up on side B"


def test_a_guest_already_heard_is_not_someone_who_turns_up() -> None:
    this_release = release(
        tracks=[("A1", "Opener", 300), ("B1", "Duet", 300)],
        guests={"A1": ["Nina Simone"], "B1": ["Nina Simone"]},
    )

    assert guest_ahead(fact_context(this_release, "A")) is None


def test_a_long_track_still_to_come_is_named_with_its_side_and_length() -> None:
    this_release = release(
        tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 17 * 60 + 29)]
    )

    text = long_track_ahead(fact_context(this_release, "A"))

    assert text == "Side B holds the longest track on the album, at 17:29"


def test_a_longest_track_under_the_bar_is_not_worth_its_length() -> None:
    this_release = release(tracks=[("A1", "Opener", 120), ("B1", "Closer", 200)])

    assert long_track_ahead(fact_context(this_release, "A")) is None


def test_two_tracks_tied_for_longest_leave_neither_the_longest() -> None:
    this_release = release(tracks=[("A1", "Opener", 400), ("B1", "Closer", 400)])

    assert long_track_ahead(fact_context(this_release, "A")) is None


def test_a_longer_side_ahead_is_named_with_the_difference() -> None:
    this_release = release(tracks=[("A1", "Short one", 600), ("B1", "Long one", 852)])

    text = side_shape_ahead(fact_context(this_release, "A"))

    assert text == "Side B runs 4:12 longer than side A"


def test_a_shorter_side_ahead_is_named_as_shorter() -> None:
    this_release = release(tracks=[("A1", "Long one", 852), ("B1", "Short one", 600)])

    text = side_shape_ahead(fact_context(this_release, "A"))

    assert text == "Side B runs 4:12 shorter than side A"


def test_two_sides_of_much_the_same_length_say_nothing() -> None:
    this_release = release(tracks=[("A1", "One", 600), ("B1", "Another", 630)])

    assert side_shape_ahead(fact_context(this_release, "A")) is None


def test_the_last_side_has_no_side_ahead_of_it() -> None:
    this_release = release(tracks=[("A1", "One", 600), ("B1", "Another", 900)])

    assert side_shape_ahead(fact_context(this_release, "B")) is None


def test_a_track_still_to_come_that_is_on_another_record_names_both() -> None:
    this_release = release(
        1, tracks=[("A1", "Opener", 300), ("B1", "Caravan Nights", 300)]
    )
    other_release = release(
        2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)]
    )

    text = shared_title_ahead(
        fact_context(this_release, "A", [this_release, other_release])
    )

    assert text == '"Caravan Nights" is on side B and on Ellington\'s "Record 2"'


def test_a_track_still_to_come_on_no_other_record_says_nothing() -> None:
    this_release = release(
        tracks=[("A1", "Opener", 300), ("B1", "Caravan Nights", 300)]
    )

    assert (
        shared_title_ahead(fact_context(this_release, "A", [this_release, *filler(12)]))
        is None
    )


def test_a_side_that_has_not_come_round_in_months_says_when_it_last_did() -> None:
    context = context_in_window(
        B=(BEGAN + timedelta(days=10),), now=BEGAN + timedelta(days=400)
    )

    text = side_gone_cold(context)

    assert text == "Side B has not come round since March 2024"


def test_a_side_played_last_month_has_not_gone_cold() -> None:
    context = context_in_window(
        B=(BEGAN + timedelta(days=20),), now=BEGAN + timedelta(days=40)
    )

    assert side_gone_cold(context) is None


def test_a_side_already_played_tonight_out_of_order_has_come_round() -> None:
    tonight = BEGAN + timedelta(days=400)
    context = context_in_window(
        B=(BEGAN + timedelta(days=10), tonight), now=tonight + timedelta(minutes=30)
    )

    assert side_gone_cold(context) is None


def test_a_side_played_far_more_than_the_other_names_both_counts() -> None:
    context = context_in_window(
        A=tuple(BEGAN + timedelta(days=n) for n in range(6)),
        B=(BEGAN + timedelta(days=10),),
    )

    text = side_imbalance(context)

    assert text == "Side A has gone on 6 times to side B's 1 since March 2024"


def test_two_sides_played_about_as_often_say_nothing() -> None:
    context = context_in_window(
        A=(BEGAN, BEGAN + timedelta(days=1)),
        B=(BEGAN + timedelta(days=2),),
    )

    assert side_imbalance(context) is None


def context_in_window(
    *, now: datetime | None = None, **sides: tuple[datetime, ...]
) -> FactContext:
    every = tuple(sorted(at for moments in sides.values() for at in moments))
    return fact_context(
        release(1, tracks=TWO_SIDES),
        "A",
        history=History(
            began_at=BEGAN,
            plays={
                1: ReleasePlays(at=every, sides=dict(sides), last_ended_at=every[-1])
            },
        ),
        now=LONG_AFTER if now is None else now,
    )


TWO_SIDES = [("A1", "One", 300), ("B1", "Two", 300)]
