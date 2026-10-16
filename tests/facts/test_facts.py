from datetime import datetime, timedelta

import pytest

from now_spinning.facts import CATALOG, FactContext, rank
from now_spinning.facts.fact import FactGroup, FactShape
from now_spinning.history import History, ReleasePlays, ToldFacts
from now_spinning.playback import Fact
from tests.facts.contexts import NOW, fact_context
from tests.facts.releases import release


@pytest.mark.parametrize(("side", "expected"), [("A", "B"), ("B", "C"), ("C", None)])
def test_the_side_ahead_is_the_next_one_in_tracklist_order(
    side: str, expected: str | None
) -> None:
    assert fact_context(release(tracks=DOUBLE), side).next_side == expected


def test_every_side_after_this_one_is_still_to_come() -> None:
    context = fact_context(release(tracks=DOUBLE), "A")

    assert [track.title for track in context.later] == ["Two", "Three"]


DOUBLE = [("A1", "One", 300), ("B1", "Two", 300), ("C1", "Three", 300)]


def test_a_tracklist_naming_no_sides_has_nothing_ahead_of_it() -> None:
    numbered = release(tracks=[("1", "One", 300), ("2", "Two", 300)])

    assert fact_context(numbered, "").next_side is None


def test_the_record_on_the_platter_is_left_out_of_the_comparison() -> None:
    this_release = release(1)
    other_release = release(2)

    context = fact_context(this_release, "A", [this_release, other_release])

    assert context.others == (other_release,)


def test_the_minimum_collection_counts_masters_rather_than_pressings() -> None:
    this_release = release(1, master_id=7)
    pressings = [release(2, master_id=7), release(3, master_id=7)]

    context = fact_context(this_release, "A", [this_release, *pressings, release(4)])

    assert context.masters == 2


def test_the_rarest_fact_that_fired_is_the_one_to_show() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    fact = _best(fact_context(release(), "A"), catalog=catalog)

    assert fact is not None
    assert fact.text == "rare"


def test_a_shape_that_did_not_fire_is_not_ranked() -> None:
    catalog = (always("said", rarity=0.5), never())

    assert [
        fact.shape for fact in rank(fact_context(release(), "A"), catalog=catalog)
    ] == ["shape"]


def test_a_side_ending_nothing_can_speak_about_is_answered_with_nothing() -> None:
    assert _best(fact_context(release(), "A"), catalog=(never(),)) is None


def never(*, id: str = "quiet") -> FactShape:
    return FactShape(id, FactGroup.PLAYED, 1.0, lambda _: None)


def test_a_fact_carries_the_shape_and_group_that_made_it() -> None:
    catalog = (always("said", rarity=0.5, id="longest_side"),)

    fact = _best(fact_context(release(), "A"), catalog=catalog)

    assert fact is not None
    assert (fact.shape, fact.group) == ("longest_side", FactGroup.PLAYED)


def test_no_two_shapes_answer_to_the_same_name() -> None:
    ids = [shape.id for shape in CATALOG]

    assert len(ids) == len(set(ids))


def test_a_shape_told_about_this_record_lately_is_held_behind_the_rest() -> None:
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = fact_context(
        release(1), "A", history=told(shapes={(1, "rare"): NOW - timedelta(days=1)})
    )

    fact = _best(context, catalog=catalog)

    assert fact is not None
    assert fact.text == "new"


def test_a_shape_told_long_enough_ago_may_be_told_again() -> None:
    catalog = (
        always("said before", rarity=0.99, id="rare"),
        always("new", rarity=0.5, id="common"),
    )
    context = fact_context(
        release(1), "A", history=told(shapes={(1, "rare"): NOW - timedelta(days=400)})
    )

    fact = _best(context, catalog=catalog)

    assert fact is not None
    assert fact.text == "said before"


def test_a_shape_told_about_a_different_record_says_nothing_about_this_one() -> None:
    catalog = (
        always("rare", rarity=0.99, id="rare"),
        always("common", rarity=0.5, id="common"),
    )
    context = fact_context(
        release(1), "A", history=told(shapes={(2, "rare"): NOW - timedelta(days=1)})
    )

    fact = _best(context, catalog=catalog)

    assert fact is not None
    assert fact.text == "rare"


def test_the_group_used_least_recently_wins_over_the_rarer_shape() -> None:
    catalog = (
        in_group("about the side just played", FactGroup.PLAYED, rarity=0.99, id="a"),
        in_group("about the side ahead", FactGroup.AHEAD, rarity=0.5, id="b"),
    )
    context = fact_context(
        release(1), "A", history=told(groups={"played": NOW - timedelta(minutes=20)})
    )

    fact = _best(context, catalog=catalog)

    assert fact is not None
    assert fact.text == "about the side ahead"


def test_a_group_never_used_comes_before_every_group_that_has_been() -> None:
    catalog = (
        in_group("used lately", FactGroup.PLAYED, rarity=0.99, id="a"),
        in_group("never used", FactGroup.COLLECTION, rarity=0.5, id="b"),
    )
    context = fact_context(
        release(1), "A", history=told(groups={"played": NOW - timedelta(days=400)})
    )

    fact = _best(context, catalog=catalog)

    assert fact is not None
    assert fact.text == "never used"


def test_a_shape_told_after_an_earlier_side_of_this_play_is_not_told_again() -> None:
    side_a_began, side_a_ended = (
        NOW - timedelta(minutes=50),
        NOW - timedelta(minutes=27),
    )
    history = History(
        plays={1: ReleasePlays(at=(side_a_began,), last_ended_at=side_a_ended)},
        told_facts=ToldFacts({(1, "only"): side_a_ended}, {}),
    )
    context = fact_context(
        release(1),
        "B",
        history=history,
        side_started_at=NOW - timedelta(minutes=23),
    )

    assert (
        rank(context, catalog=(always("said at side A", rarity=0.5, id="only"),)) == []
    )


def test_a_shape_told_in_an_earlier_play_may_close_this_one() -> None:
    context = fact_context(
        release(1), "A", history=told(shapes={(1, "only"): NOW - timedelta(days=1)})
    )

    fact = _best(context, catalog=(always("said yesterday", rarity=0.5, id="only"),))

    assert fact is not None
    assert fact.text == "said yesterday"


def told(
    *,
    shapes: dict[tuple[int, str], datetime] | None = None,
    groups: dict[str, datetime] | None = None,
) -> History:
    return History(told_facts=ToldFacts(shapes or {}, groups or {}))


def in_group(text: str, group: FactGroup, *, rarity: float, id: str) -> FactShape:
    return FactShape(id, group, rarity, lambda _: text)


def test_an_install_with_nothing_told_before_ranks_on_rarity_alone() -> None:
    catalog = (
        always("common", rarity=0.5, id="common"),
        always("rare", rarity=0.99, id="rare"),
    )

    fact = _best(fact_context(release(1), "A"), catalog=catalog)

    assert fact is not None
    assert fact.text == "rare"


def always(text: str, *, rarity: float, id: str = "shape") -> FactShape:
    return FactShape(id, FactGroup.PLAYED, rarity, lambda _: text)


def _best(context: FactContext, *, catalog: tuple[FactShape, ...]) -> Fact | None:
    ranked = rank(context, catalog=catalog)
    return ranked[0] if ranked else None
