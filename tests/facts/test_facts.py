"""What a side ending is given: which side is which, and which fact wins."""

from datetime import UTC, datetime, timedelta

import pytest

from now_spinning.facts import CATALOG, Context, rank
from now_spinning.facts.fact import Group, Shape, clock
from now_spinning.history import Told
from now_spinning.playback import Fact
from tests.facts.shelf import release


def _best(
    context: Context, *, catalog: tuple[Shape, ...], told: Told | None = None
) -> Fact | None:
    """The fact a side ending would be given, which is the top of the ranking."""
    ranked = rank(context, told=told, catalog=catalog)
    return ranked[0] if ranked else None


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

    chosen = _best(Context(release(), "A"), catalog=catalog)

    assert chosen is not None
    assert chosen.text == "rare"


def test_a_shape_that_did_not_fire_is_not_ranked() -> None:
    catalog = (always("said", rarity=0.5), never())

    assert [fact.shape for fact in rank(Context(release(), "A"), catalog=catalog)] == [
        "shape"
    ]


def test_a_side_ending_nothing_can_speak_about_is_answered_with_nothing() -> None:
    assert _best(Context(release(), "A"), catalog=(never(),)) is None


def test_a_fact_carries_the_shape_and_group_that_made_it() -> None:
    catalog = (always("said", rarity=0.5, id="longest_side"),)

    chosen = _best(Context(release(), "A"), catalog=catalog)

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


# -- what was said before -------------------------------------------------------

NOW = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)


def told(
    *,
    shapes: dict[tuple[int, str], datetime] | None = None,
    groups: dict[str, datetime] | None = None,
) -> Told:
    return Told(shapes or {}, groups or {})


def in_group(text: str, group: Group, *, rarity: float, id: str) -> Shape:
    return Shape(id, group, rarity, lambda _: text)


def test_a_shape_said_about_this_record_lately_is_held_behind_the_rest() -> None:
    """The same sentence twice about the same record reads as a display
    that has run out of things to say."""
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = Context(release(1), "A", now=NOW)

    chosen = _best(
        context,
        catalog=catalog,
        told=told(shapes={(1, "rare"): NOW - timedelta(days=1)}),
    )

    assert chosen is not None
    assert chosen.text == "new"


def test_a_shape_said_long_enough_ago_may_be_said_again() -> None:
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = Context(release(1), "A", now=NOW)

    chosen = _best(
        context,
        catalog=catalog,
        told=told(shapes={(1, "rare"): NOW - timedelta(days=400)}),
    )

    assert chosen is not None
    assert chosen.text == "said before"


def test_a_shape_said_about_a_different_record_says_nothing_about_this_one() -> None:
    catalog = (
        always("rare", rarity=0.99, id="rare"),
        always("common", rarity=0.5, id="common"),
    )
    context = Context(release(1), "A", now=NOW)

    chosen = _best(
        context,
        catalog=catalog,
        told=told(shapes={(2, "rare"): NOW - timedelta(days=1)}),
    )

    assert chosen is not None
    assert chosen.text == "rare"


def test_the_group_used_least_recently_wins_over_the_rarer_shape() -> None:
    """Without this the side just played is talked about twice running
    while the side ahead goes unmentioned."""
    catalog = (
        in_group("about the side just played", Group.PLAYED, rarity=0.99, id="a"),
        in_group("about the side ahead", Group.AHEAD, rarity=0.5, id="b"),
    )
    context = Context(release(1), "A", now=NOW)

    chosen = _best(
        context,
        catalog=catalog,
        told=told(groups={"played": NOW - timedelta(minutes=20)}),
    )

    assert chosen is not None
    assert chosen.text == "about the side ahead"


def test_a_group_never_used_comes_before_every_group_that_has_been() -> None:
    catalog = (
        in_group("used lately", Group.PLAYED, rarity=0.99, id="a"),
        in_group("never used", Group.SHELF, rarity=0.5, id="b"),
    )
    context = Context(release(1), "A", now=NOW)

    chosen = _best(
        context,
        catalog=catalog,
        told=told(groups={"played": NOW - timedelta(days=400)}),
    )

    assert chosen is not None
    assert chosen.text == "never used"


def test_an_install_with_nothing_said_before_ranks_on_rarity_alone() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    chosen = _best(Context(release(1), "A"), catalog=catalog)

    assert chosen is not None
    assert chosen.text == "rare"
