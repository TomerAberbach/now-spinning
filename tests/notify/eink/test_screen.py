import pytest

from now_spinning.collection.places import Place
from now_spinning.notify.eink.screen import (
    ROTATION,
    IdleSlot,
    Origin,
    Stage,
    origin_texts,
    slot_after,
    slots_from,
    stage_label,
)

HACKENSACK = Place(latitude=40.8845, longitude=-74.0578)


@pytest.mark.parametrize(
    "stages,text",
    [
        ((Stage.RECORDED,), "Recorded at Van Gelder Studio"),
        ((Stage.RECORDED, Stage.CUT), "Recorded and cut at Van Gelder Studio"),
        (
            (Stage.MIXED, Stage.MASTERED, Stage.CUT),
            "Mixed, mastered and cut at Van Gelder Studio",
        ),
        ((Stage.PRINTED,), "Sleeve printed at Van Gelder Studio"),
    ],
    ids=["one stage", "two stages", "three stages", "the sleeve"],
)
def test_an_origin_names_its_stages_and_its_company(
    stages: tuple[Stage, ...], text: str
) -> None:
    assert origin_texts([Origin("Van Gelder Studio", stages, HACKENSACK)]) == [text]


def test_companies_that_did_the_same_stages_share_a_phrase() -> None:
    origins = [
        Origin("Forum Theatre", (Stage.RECORDED,), HACKENSACK),
        Origin("Capitol Studios", (Stage.RECORDED,), HACKENSACK),
        Origin("RTI", (Stage.PLATED, Stage.PRESSED), HACKENSACK),
        Origin("Radio Recorders", (Stage.RECORDED,), HACKENSACK),
    ]

    assert origin_texts(origins) == [
        "Recorded at Forum Theatre, Capitol Studios and Radio Recorders",
        "Plated and pressed at RTI",
    ]


def test_an_origin_is_labelled_with_its_stages() -> None:
    origin = Origin("Van Gelder Studio", (Stage.RECORDED, Stage.CUT), HACKENSACK)

    assert stage_label(origin) == "Recorded · Cut"


def test_the_rotation_runs_in_a_fixed_cycle() -> None:
    assert slots_from(IdleSlot.LISTENING) == ROTATION
    assert slots_from(IdleSlot.ORIGINS) == (IdleSlot.ORIGINS, *ROTATION[:-1])


def test_the_slot_after_the_last_is_the_first() -> None:
    assert slot_after(IdleSlot.ORIGINS) == IdleSlot.LISTENING
