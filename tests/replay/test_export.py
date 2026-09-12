"""Deriving an example's truth from a session journal."""

from __future__ import annotations

from typing import Any

import pytest

from now_spinning.collection.release import Release, Track
from now_spinning.journal.reader import Line, parsed
from now_spinning.replay.example import (
    Anchor,
    Example,
    TrackStart,
    TruthIdentification,
)
from now_spinning.replay.export import (
    Answer,
    answers,
    derive,
    fingerprinted_start,
    identifications,
    keep_reviewed_starts,
    measured_starts,
    music_onsets,
    noise_floor,
    place_tracks,
    played_release,
    read_session,
    rebase,
)

RELEASE = Release(
    discogs_id=1,
    title="Marbled",
    artist="Abhi the Nomad",
    tracks=(
        Track("A1", "Mama Bling", 20_000),
        Track("A2", "Dogs", 20_000),
        Track("A3", "Marbled", None),
    ),
)


def release_line(release: Release = RELEASE, t: float = 0.0) -> dict[str, Any]:
    return {
        "t": t,
        "kind": "collection.release",
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
        "tracklist": [
            {
                "position": track.position,
                "side": track.side,
                "index": track.index,
                "title": track.title,
                "duration_ms": track.duration_ms,
            }
            for track in release.tracks
        ],
    }


def levels_line(t: float, dbfs: list[float], block_ms: int = 100) -> dict[str, Any]:
    """A session's levels entry, written after its last block."""
    return {"t": t, "kind": "levels", "block_ms": block_ms, "dbfs": dbfs}


def transition(
    t: float, next_state: str, floor: float | None = -85.0
) -> dict[str, Any]:
    return {
        "t": t,
        "kind": "state.transition",
        "prev": "silence",
        "next": next_state,
        "level_dbfs": -50.0,
        "floor": floor,
        "rule": "x",
    }


def acr(
    title: str, play_offset_ms: int, sample_end_ms: int = 5000, **rest: Any
) -> dict[str, Any]:
    music = {
        "title": title,
        "score": 90,
        "play_offset_ms": play_offset_ms,
        "sample_end_time_offset_ms": sample_end_ms,
        "artists": [{"name": "Abhi the Nomad"}],
        "album": {"name": "Marbled"},
        "duration_ms": 20_000,
        **rest,
    }
    return {"status": {"code": 0}, "metadata": {"music": [music]}}


NO_RESULT = {"status": {"code": 1001}}


def identify(
    t: float, raw: dict[str, Any], *, accepted: str | None = None, clip_s: float = 10.0
) -> list[dict[str, Any]]:
    """The request, the response and the acceptance, as a session writes them."""
    lines = [
        {
            "t": t,
            "kind": "identify.request",
            "attempt": 1,
            "seconds": clip_s,
            "clip_start_t": t - clip_s,
            "clip_end_t": t,
            "bytes": 1,
        },
        {
            "t": t + 1.0,
            "kind": "identify.response",
            "matched": True,
            "latency_ms": 1000,
            "raw": raw,
        },
    ]
    if accepted is not None:
        lines.append(
            {
                "t": t + 1.0,
                "kind": "identify.accepted",
                "release_id": RELEASE.discogs_id,
                "artist": RELEASE.artist,
                "position": accepted,
                "title": "x",
                "confidence": 90,
                "play_offset_ms": 0,
            }
        )
    return lines


def read(*raws: dict[str, Any]) -> list[Line]:
    return list(parsed(list(raws)))


# -- the time base ------------------------------------------------------------


def test_rebase_shifts_every_time_base_key_to_the_traces_own_origin() -> None:
    shifted = rebase(
        [
            levels_line(3601.0, [-50.0] * 10),
            {
                "t": 3605.0,
                "kind": "identify.request",
                "clip_start_t": 3595.0,
                "clip_end_t": 3605.0,
                "attempt": 1,
                "seconds": 10.0,
                "bytes": 1,
            },
        ]
    )
    assert shifted[0]["t"] == 1.0
    assert (shifted[1]["t"], shifted[1]["clip_start_t"], shifted[1]["clip_end_t"]) == (
        5.0,
        -5.0,
        5.0,
    )


def test_rebase_leaves_a_trace_already_at_zero_alone() -> None:
    raws = [levels_line(1.0, [-50.0] * 10)]
    assert rebase(raws) is raws


# -- reading the session ------------------------------------------------------


def test_the_record_played_is_the_one_the_session_accepted() -> None:
    other = Release(
        discogs_id=2, title="Other", artist="Someone", tracks=RELEASE.tracks
    )
    lines = read(
        release_line(other),
        release_line(RELEASE),
        *identify(20.0, acr("Mama Bling", 0), accepted="A1"),
    )
    assert played_release(lines).discogs_id == 1


def test_a_journal_with_no_release_makes_no_example() -> None:
    with pytest.raises(ValueError, match="no collection.release"):
        played_release(read(levels_line(1.0, [-50.0] * 10)))


def test_two_records_played_is_two_examples() -> None:
    lines = read(
        release_line(),
        *identify(20.0, acr("Mama Bling", 0), accepted="A1"),
        {
            "t": 30.0,
            "kind": "identify.accepted",
            "release_id": 2,
            "artist": "x",
            "position": "A1",
            "title": "x",
            "confidence": 90,
            "play_offset_ms": 0,
        },
    )
    with pytest.raises(ValueError, match="2 records played"):
        played_release(lines)


def test_a_session_is_read_on_its_own_origin_with_its_trace_laid_out() -> None:
    session = read_session(
        [release_line(), levels_line(3601.0, [-50.0] * 10, block_ms=100)]
    )
    assert session.block_ms == 100
    assert session.levels == [-50.0] * 10
    assert session.header == []


def test_a_session_with_no_levels_makes_no_example() -> None:
    with pytest.raises(ValueError, match="no level trace"):
        read_session([release_line()])


# -- the answers --------------------------------------------------------------


def test_answers_pair_each_response_with_its_request_and_acceptance() -> None:
    lines = read(
        *identify(20.0, acr("Mama Bling", 3000), accepted="A1"),
        *identify(40.0, NO_RESULT),
    )

    heard = answers(lines)

    assert [(a.clip_start_t, a.clip_end_t, a.t, a.position) for a in heard] == [
        (10.0, 20.0, 21.0, "A1"),
        (30.0, 40.0, 41.0, None),
    ]
    assert heard[0].recording is not None and heard[0].recording.title == "Mama Bling"
    assert heard[1].recording is None


def test_a_fingerprint_times_the_start_against_the_clip_it_measured() -> None:
    """The offset is where the recording had got to ``sample_end_ms`` into
    the clip, and neither the clip's end nor the response's moment."""
    (answer,) = answers(
        read(*identify(20.0, acr("Mama Bling", 3000, sample_end_ms=5000)))
    )
    assert fingerprinted_start(answer) == 10.0 + 5.0 - 3.0


def test_an_answer_with_no_offset_times_nothing() -> None:
    (answer,) = answers(read(*identify(20.0, NO_RESULT)))
    assert fingerprinted_start(answer) is None


def test_retries_of_one_track_collapse_to_their_median() -> None:
    heard = [
        Answer(10.0, 20.0, 21.0, _recording("Mama Bling", 3000), "A1"),
        Answer(15.0, 25.0, 26.0, _recording("Mama Bling", 8200), "A1"),
        Answer(20.0, 30.0, 31.0, _recording("Mama Bling", 13100), "A1"),
    ]
    named, unnamed = measured_starts(heard, RELEASE)
    assert named == {"A1": 11.9}
    assert unnamed == []


def test_an_unaccepted_answer_is_named_by_its_title() -> None:
    heard = [Answer(10.0, 20.0, 21.0, _recording("dogs", 3000), None)]
    named, _ = measured_starts(heard, RELEASE)
    assert named == {"A2": 12.0}


def test_a_title_the_tracklist_lacks_comes_back_unnamed() -> None:
    heard = [Answer(10.0, 20.0, 21.0, _recording("Hidden Track", 3000), None)]
    named, unnamed = measured_starts(heard, RELEASE)
    assert named == {}
    assert unnamed == [(12.0, "Hidden Track")]


def test_a_second_playing_of_the_side_is_left_out() -> None:
    heard = [
        Answer(10.0, 20.0, 21.0, _recording("Mama Bling", 3000), "A1"),
        Answer(310.0, 320.0, 321.0, _recording("Mama Bling", 3000), "A1"),
    ]
    named, _ = measured_starts(heard, RELEASE)
    assert named == {"A1": 12.0}


def _recording(title: str, play_offset_ms: int) -> Any:
    from now_spinning.identify.acrcloud import parse_response

    return parse_response(acr(title, play_offset_ms))[0]


# -- the trace ----------------------------------------------------------------


def test_a_music_onset_is_walked_back_to_the_last_quiet_block() -> None:
    levels = [-85.0] * 10 + [-30.0] * 10
    lines = read(transition(1.5, "playing"))
    assert music_onsets(lines, 100, levels) == [1.0]


def test_the_noise_floor_is_the_first_transitions() -> None:
    lines = read(
        transition(1.0, "playing", floor=None), transition(2.0, "silence", floor=-84.26)
    )
    assert noise_floor(lines) == -84.3


def test_no_transition_means_no_floor() -> None:
    assert noise_floor([]) is None


# -- placing ------------------------------------------------------------------


def test_a_fingerprint_names_its_own_track() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0, "A2": 25.0}, [], []) == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(25.0, "A2", Anchor.FINGERPRINT),
        TrackStart(45.0, "A3", Anchor.EXTRAPOLATED),
    ]


def test_an_onset_near_where_the_durations_expect_a_track_is_its_boundary() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0}, [], [5.0, 26.0]) == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(26.0, "A2", Anchor.BOUNDARY),
        TrackStart(46.0, "A3", Anchor.EXTRAPOLATED),
    ]


def test_an_onset_far_from_the_expected_start_is_a_quiet_passage() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0}, [], [5.0, 90.0]) == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(25.0, "A2", Anchor.EXTRAPOLATED),
        TrackStart(45.0, "A3", Anchor.EXTRAPOLATED),
    ]


def test_a_fingerprint_given_another_title_times_the_next_unplaced_track() -> None:
    starts = place_tracks(RELEASE, {"A1": 5.0, "A2": 25.0}, [(47.5, "Hidden")], [])
    assert starts[-1] == TrackStart(47.5, "A3", Anchor.MISMATCH)


def test_a_track_with_nothing_to_place_it_is_left_out() -> None:
    assert place_tracks(RELEASE, {}, [], []) == []


# -- re-export ----------------------------------------------------------------


def previous_example(a1: Anchor, a2: Anchor) -> Example:
    return Example(
        release=RELEASE,
        block_ms=100,
        levels=[],
        track_starts=[TrackStart(5.0, "A1", a1), TrackStart(30.0, "A2", a2)],
    )


def test_a_reviewed_start_outlives_a_guess() -> None:
    starts = keep_reviewed_starts(
        previous_example(Anchor.FINGERPRINT, Anchor.MANUAL),
        [
            TrackStart(5.0, "A1", Anchor.FINGERPRINT),
            TrackStart(25.0, "A2", Anchor.BOUNDARY),
        ],
    )
    assert starts == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(30.0, "A2", Anchor.MANUAL),
    ]


def test_a_fingerprint_overwrites_a_reviewed_start() -> None:
    starts = keep_reviewed_starts(
        previous_example(Anchor.FINGERPRINT, Anchor.MANUAL),
        [
            TrackStart(5.0, "A1", Anchor.FINGERPRINT),
            TrackStart(25.0, "A2", Anchor.FINGERPRINT),
        ],
    )
    assert starts == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(25.0, "A2", Anchor.FINGERPRINT),
    ]


def test_a_track_this_export_could_not_place_keeps_what_it_had() -> None:
    starts = keep_reviewed_starts(
        previous_example(Anchor.FINGERPRINT, Anchor.LEGACY),
        [TrackStart(5.0, "A1", Anchor.FINGERPRINT)],
    )
    assert starts == [
        TrackStart(5.0, "A1", Anchor.FINGERPRINT),
        TrackStart(30.0, "A2", Anchor.LEGACY),
    ]


def test_with_nothing_committed_the_starts_stand() -> None:
    starts = [TrackStart(5.0, "A1", Anchor.BOUNDARY)]
    assert keep_reviewed_starts(None, starts) == starts


# -- the answers as truth -----------------------------------------------------


def test_an_answer_is_filed_under_the_track_playing_when_the_clip_ended() -> None:
    heard = [
        Answer(10.0, 20.0, 21.0, _recording("Mama Bling", 3000), "A1"),
        Answer(30.0, 40.0, 41.0, None, None),
    ]
    reports = identifications(
        heard, RELEASE, [TrackStart(5.0, "A1"), TrackStart(25.0, "A2")]
    )
    assert reports == [
        (20.0, TruthIdentification(position="A1", confidence=90)),
        (40.0, TruthIdentification(position="A2", matched=False)),
    ]


def test_only_what_differs_from_the_tracklist_is_recorded() -> None:
    heard = [Answer(10.0, 20.0, 21.0, _recording("Mama Bling (Live)", 3000), "A1")]
    (report,) = identifications(heard, RELEASE, [TrackStart(5.0, "A1")])
    assert report[1] == TruthIdentification(
        position="A1", title="Mama Bling (Live)", confidence=90
    )


def test_an_answer_before_the_first_track_is_dropped() -> None:
    heard = [Answer(0.0, 2.0, 3.0, _recording("Mama Bling", 3000), "A1")]
    assert identifications(heard, RELEASE, [TrackStart(5.0, "A1")]) == []


# -- the whole derivation -----------------------------------------------------


def test_derive_builds_the_example_a_session_supports() -> None:
    quiet, loud = [-85.0] * 10, [-30.0] * 10
    session = read_session(
        [
            release_line(),
            *[
                levels_line(float(second), quiet if second in (1, 2, 24) else loud)
                for second in range(1, 60)
            ],
            transition(2.0, "playing", floor=-84.0),
            *identify(15.0, acr("Mama Bling", 3000, sample_end_ms=5000), accepted="A1"),
            transition(24.0, "playing"),
        ]
    )

    export = derive(session)

    assert export.example.track_starts == [
        TrackStart(7.0, "A1", Anchor.FINGERPRINT),
        TrackStart(24.0, "A2", Anchor.BOUNDARY),
        TrackStart(44.0, "A3", Anchor.EXTRAPOLATED),
    ]
    assert export.example.noise_floor_dbfs == -84.0
    assert export.example.identifications == [
        (15.0, TruthIdentification(position="A1", confidence=90))
    ]
    assert export.unplaced == ()
