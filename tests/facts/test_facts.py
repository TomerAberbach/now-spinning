"""What a side ending is given: which side is which, and which fact wins."""

import pytest

from now_spinning.facts import CATALOG, Context, best, rank
from now_spinning.facts.fact import Group, Shape, clock
from tests.facts.shelf import release

DOUBLE = [("A1", "One", 300), ("B1", "Two", 300), ("C1", "Three", 300)]


def always(text: str, *, rarity: float, id: str = "shape") -> Shape:
    return Shape(id, Group.PLAYED, rarity, lambda _: text)


def never(*, id: str = "quiet") -> Shape:
    return Shape(id, Group.PLAYED, 1.0, lambda _: None)


# -- which side is which ------------------------------------------------------


@pytest.mark.parametrize(("side", "expected"), [("A", "B"), ("B", "C"), ("C", None)])
def test_the_side_ahead_is_the_next_one_in_tracklist_order(
    side: str, expected: str | None
) -> None:
    assert Context(release(tracks=DOUBLE), side).next_side == expected


def test_every_side_after_this_one_is_still_to_come() -> None:
    context = Context(release(tracks=DOUBLE), "A")

    assert [track.title for track in context.later] == ["Two", "Three"]


def test_a_tracklist_naming_no_sides_has_nothing_ahead_of_it() -> None:
    numbered = release(tracks=[("1", "One", 300), ("2", "Two", 300)])

    assert Context(numbered, "").next_side is None


def test_the_record_on_the_platter_is_not_part_of_the_shelf_it_is_compared_to() -> None:
    here = release(1)
    other = release(2)

    assert Context(here, "A", [here, other]).others == [other]


# -- which fact wins ----------------------------------------------------------


def test_the_rarest_fact_that_fired_is_the_one_to_show() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    chosen = best(Context(release(), "A"), catalog=catalog)

    assert chosen is not None
    assert chosen.text == "rare"


def test_a_shape_that_did_not_fire_is_not_ranked() -> None:
    catalog = (always("said", rarity=0.5), never())

    assert [fact.shape for fact in rank(Context(release(), "A"), catalog=catalog)] == [
        "shape"
    ]


def test_a_side_ending_nothing_can_speak_about_is_answered_with_nothing() -> None:
    assert best(Context(release(), "A"), catalog=(never(),)) is None


def test_a_fact_carries_the_shape_and_group_that_made_it() -> None:
    catalog = (always("said", rarity=0.5, id="longest_side"),)

    chosen = best(Context(release(), "A"), catalog=catalog)

    assert chosen is not None
    assert (chosen.shape, chosen.group) == ("longest_side", Group.PLAYED)


# -- the catalog itself -------------------------------------------------------


def test_no_two_shapes_answer_to_the_same_name() -> None:
    ids = [shape.id for shape in CATALOG]

    assert len(ids) == len(set(ids))


# -- how a length reads -------------------------------------------------------


@pytest.mark.parametrize(
    ("ms", "expected"),
    [
        (252_000, "4:12"),
        (9_000, "0:09"),
        (3_750_000, "1:02:30"),
    ],
)
def test_a_length_reads_the_way_a_sleeve_prints_one(ms: int, expected: str) -> None:
    assert clock(ms) == expected
