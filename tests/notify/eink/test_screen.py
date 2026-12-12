from datetime import UTC, datetime

import pytest

from now_spinning.notify.eink.screen import (
    CardScreen,
    HeldScreen,
    StatusKind,
    StatusScreen,
    origin_texts,
    screen_for,
    stage_label,
)
from now_spinning.place import Place
from now_spinning.playback import (
    NowPlayingSnapshot,
    ReleaseInfo,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
)
from now_spinning.stats.origins import Origin, Stage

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


def _track(side: str, index: int, title: str) -> TrackInfo:
    return TrackInfo(
        side=side, position=f"{side}{index}", index=index, title=title, duration_ms=None
    )


@pytest.mark.parametrize(
    "next_track,up_next",
    [
        (_track("A", 2, "Solar"), "Solar"),
        (_track("B", 2, "Milestones"), "End of side"),
        (None, "End of record"),
    ],
    ids=["same side", "other side", "no next track"],
)
def test_a_card_shows_the_next_track_or_what_ends_with_this_one(
    next_track: TrackInfo | None, up_next: str
) -> None:
    now_playing = NowPlayingSnapshot(
        release=ReleaseInfo(1, "Bill Evans", "Sunday", None),
        track=_track("A", 1, "Gloria's Step"),
        play_offset_ms=0,
        fingerprint_id=None,
        title_similarity=None,
        next_track=next_track,
    )

    card_screen = screen_for(TrackIdentified(AT, now_playing), None)

    assert isinstance(card_screen, CardScreen)
    assert card_screen.up_next == up_next


@pytest.mark.parametrize(
    "record_ended,kind",
    [(False, StatusKind.END_OF_SIDE), (True, StatusKind.END_OF_RECORD)],
    ids=["side", "record"],
)
def test_a_side_running_out_is_held_over_the_end_it_is(
    record_ended: bool, kind: StatusKind
) -> None:
    track_ended = TrackEnded(AT, side_ended=True, record_ended=record_ended)

    assert screen_for(track_ended, None) == HeldScreen(StatusScreen(kind))


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)
