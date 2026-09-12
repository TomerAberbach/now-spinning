from datetime import UTC, datetime, timedelta

import pytest

from now_spinning.facts import CATALOG, FactContext, rank
from now_spinning.facts.fact import FactGroup, FactShape, clock_text
from now_spinning.history import ToldFacts
from now_spinning.playback import Fact
from tests.facts.releases import release


def _best(
    context: FactContext,
    *,
    catalog: tuple[FactShape, ...],
    told_facts: ToldFacts | None = None,
) -> Fact | None:
    ranked = rank(context, told_facts=told_facts, catalog=catalog)
    return ranked[0] if ranked else None


DOUBLE = [("A1", "One", 300), ("B1", "Two", 300), ("C1", "Three", 300)]


def always(text: str, *, rarity: float, id: str = "shape") -> FactShape:
    return FactShape(id, FactGroup.PLAYED, rarity, lambda _: text)


def never(*, id: str = "quiet") -> FactShape:
    return FactShape(id, FactGroup.PLAYED, 1.0, lambda _: None)


@pytest.mark.parametrize(("side", "expected"), [("A", "B"), ("B", "C"), ("C", None)])
def test_the_side_ahead_is_the_next_one_in_tracklist_order(
    side: str, expected: str | None
) -> None:
    assert FactContext(release(tracks=DOUBLE), side).next_side == expected


def test_every_side_after_this_one_is_still_to_come() -> None:
    context = FactContext(release(tracks=DOUBLE), "A")

    assert [track.title for track in context.later] == ["Two", "Three"]


def test_a_tracklist_naming_no_sides_has_nothing_ahead_of_it() -> None:
    numbered = release(tracks=[("1", "One", 300), ("2", "Two", 300)])

    assert FactContext(numbered, "").next_side is None


def test_the_record_on_the_platter_is_not_part_of_the_shelf_it_is_compared_to() -> None:
    this_release = release(1)
    other_release = release(2)

    assert FactContext(this_release, "A", [this_release, other_release]).others == [
        other_release
    ]


def test_the_rarest_fact_that_fired_is_the_one_to_show() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    fact = _best(FactContext(release(), "A"), catalog=catalog)

    assert fact is not None
    assert fact.text == "rare"


def test_a_shape_that_did_not_fire_is_not_ranked() -> None:
    catalog = (always("said", rarity=0.5), never())

    assert [
        fact.shape for fact in rank(FactContext(release(), "A"), catalog=catalog)
    ] == ["shape"]


def test_a_side_ending_nothing_can_speak_about_is_answered_with_nothing() -> None:
    assert _best(FactContext(release(), "A"), catalog=(never(),)) is None


def test_a_fact_carries_the_shape_and_group_that_made_it() -> None:
    catalog = (always("said", rarity=0.5, id="longest_side"),)

    fact = _best(FactContext(release(), "A"), catalog=catalog)

    assert fact is not None
    assert (fact.shape, fact.group) == ("longest_side", FactGroup.PLAYED)


def test_no_two_shapes_answer_to_the_same_name() -> None:
    ids = [shape.id for shape in CATALOG]

    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    ("ms", "expected"),
    [
        (252_000, "4:12"),
        (9_000, "0:09"),
        (3_750_000, "1:02:30"),
    ],
)
def test_a_length_reads_the_way_a_sleeve_prints_one(ms: int, expected: str) -> None:
    assert clock_text(ms) == expected


NOW = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)


def told_facts(
    *,
    shapes: dict[tuple[int, str], datetime] | None = None,
    groups: dict[str, datetime] | None = None,
) -> ToldFacts:
    return ToldFacts(shapes or {}, groups or {})


def in_group(text: str, group: FactGroup, *, rarity: float, id: str) -> FactShape:
    return FactShape(id, group, rarity, lambda _: text)


def test_a_shape_told_about_this_record_lately_is_held_behind_the_rest() -> None:
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = FactContext(release(1), "A", now=NOW)

    fact = _best(
        context,
        catalog=catalog,
        told_facts=told_facts(shapes={(1, "rare"): NOW - timedelta(days=1)}),
    )

    assert fact is not None
    assert fact.text == "new"


def test_a_shape_told_long_enough_ago_may_be_told_again() -> None:
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = FactContext(release(1), "A", now=NOW)

    fact = _best(
        context,
        catalog=catalog,
        told_facts=told_facts(shapes={(1, "rare"): NOW - timedelta(days=400)}),
    )

    assert fact is not None
    assert fact.text == "said before"


def test_a_shape_told_about_a_different_record_says_nothing_about_this_one() -> None:
    catalog = (
        always("rare", rarity=0.99, id="rare"),
        always("common", rarity=0.5, id="common"),
    )
    context = FactContext(release(1), "A", now=NOW)

    fact = _best(
        context,
        catalog=catalog,
        told_facts=told_facts(shapes={(2, "rare"): NOW - timedelta(days=1)}),
    )

    assert fact is not None
    assert fact.text == "rare"


def test_the_group_used_least_recently_wins_over_the_rarer_shape() -> None:
    catalog = (
        in_group("about the side just played", FactGroup.PLAYED, rarity=0.99, id="a"),
        in_group("about the side ahead", FactGroup.AHEAD, rarity=0.5, id="b"),
    )
    context = FactContext(release(1), "A", now=NOW)

    fact = _best(
        context,
        catalog=catalog,
        told_facts=told_facts(groups={"played": NOW - timedelta(minutes=20)}),
    )

    assert fact is not None
    assert fact.text == "about the side ahead"


def test_a_group_never_used_comes_before_every_group_that_has_been() -> None:
    catalog = (
        in_group("used lately", FactGroup.PLAYED, rarity=0.99, id="a"),
        in_group("never used", FactGroup.COLLECTION, rarity=0.5, id="b"),
    )
    context = FactContext(release(1), "A", now=NOW)

    fact = _best(
        context,
        catalog=catalog,
        told_facts=told_facts(groups={"played": NOW - timedelta(days=400)}),
    )

    assert fact is not None
    assert fact.text == "never used"


def test_an_install_with_nothing_told_before_ranks_on_rarity_alone() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    fact = _best(FactContext(release(1), "A"), catalog=catalog)

    assert fact is not None
    assert fact.text == "rare"
