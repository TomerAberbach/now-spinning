from __future__ import annotations

from typing import Any

import pytest

from now_spinning.collection.release import Release, Track
from now_spinning.example import (
    Example,
    StartSource,
    TrackStart,
    TruthIdentification,
)
from now_spinning.example.export import (
    RecordedOutcome,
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
    read_journal,
    rebase,
)
from now_spinning.identify import identifications_in
from now_spinning.journal.reader import Line, parsed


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


def test_the_record_played_is_the_one_the_session_accepted() -> None:
    other_release = Release(
        discogs_id=2, title="Other", artist="Someone", tracks=RELEASE.tracks
    )
    lines = read(
        release_line(other_release),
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
    journal_contents = read_journal(
        [release_line(), levels_line(3601.0, [-50.0] * 10, block_ms=100)]
    )
    assert journal_contents.block_ms == 100
    assert journal_contents.levels == [-50.0] * 10
    assert journal_contents.header == []


def test_where_home_is_stays_out_of_the_header() -> None:
    process_started = {
        "t": 0.0,
        "kind": "process.started",
        "version": "0.1.0",
        "started_at": "2026-01-01T00:00:00+00:00",
        "config": {
            "units": "metric",
            "home": {"latitude": 52.3676, "longitude": 4.9041},
        },
    }

    journal_contents = read_journal(
        [process_started, release_line(), levels_line(1.0, [-50.0] * 10)]
    )

    assert [raw["config"] for raw in journal_contents.header] == [{"units": "metric"}]


def test_idle_long_before_the_first_transition_is_left_out() -> None:
    journal_contents = read_journal(
        [
            release_line(t=1000.0),
            levels_line(1.0, [-100.0] * 10),
            levels_line(999.0, [-80.0] * 10),
            transition(1000.0, "needle_down"),
            levels_line(1000.0, [-40.0] * 10),
        ]
    )

    assert journal_contents.levels == [-80.0] * 10 + [-40.0] * 10


def test_idle_long_after_the_last_transition_to_idle_is_left_out() -> None:
    journal_contents = read_journal(
        [
            release_line(),
            levels_line(1.0, [-40.0] * 10),
            transition(1.0, "idle"),
            levels_line(2.0, [-80.0] * 10),
            levels_line(1000.0, [-100.0] * 10),
        ]
    )

    assert journal_contents.levels == [-40.0] * 10 + [-80.0] * 10


def test_music_after_the_last_transition_to_idle_is_kept() -> None:
    journal_contents = read_journal(
        [
            release_line(),
            levels_line(1.0, [-40.0] * 10),
            transition(1.0, "idle"),
            levels_line(101.0, [-30.0] * 1000),
        ]
    )

    assert journal_contents.levels == [-40.0] * 10 + [-30.0] * 1000


def test_a_levels_entry_spanning_the_last_transition_to_idle_is_kept() -> None:
    journal_contents = read_journal(
        [
            release_line(),
            levels_line(120.0, [-80.0] * 60, block_ms=2000),
            transition(10.0, "idle"),
        ]
    )

    assert journal_contents.levels == [-80.0] * 60


def test_levels_long_after_a_last_transition_to_playing_are_kept() -> None:
    journal_contents = read_journal(
        [
            release_line(),
            transition(1.0, "playing"),
            levels_line(1.0, [-40.0] * 10),
            levels_line(101.0, [-30.0] * 1000),
        ]
    )

    assert journal_contents.levels == [-40.0] * 10 + [-30.0] * 1000


def test_a_session_with_no_levels_makes_no_example() -> None:
    with pytest.raises(ValueError, match="no level trace"):
        read_journal([release_line()])


def test_answers_pair_each_outcome_with_its_request_and_acceptance() -> None:
    lines = read(
        *identify(20.0, acr("Mama Bling", 3000), accepted="A1"),
        *identify(40.0, NO_RESULT),
    )

    paired_answers = answers(lines)

    assert [
        (answer.clip_start_t, answer.clip_end_t, answer.position)
        for answer in paired_answers
    ] == [
        (10.0, 20.0, "A1"),
        (30.0, 40.0, None),
    ]
    assert (
        paired_answers[0].identification is not None
        and paired_answers[0].identification.title == "Mama Bling"
    )
    assert paired_answers[1].identification is None


def test_an_answer_holds_the_identification_the_acceptance_seeded_from() -> None:
    ranked_first = acr("Mama Bling", 3000)["metadata"]["music"][0]
    ranked_second = acr("Dogs", 8000)["metadata"]["music"][0]
    raw = {"status": {"code": 0}, "metadata": {"music": [ranked_first, ranked_second]}}
    lines = read(
        *identify(20.0, raw),
        accepted_line(21.0, "A2", *seeded_from(raw, 1)),
    )

    (answer,) = answers(lines)

    assert answer.identification is not None
    assert (answer.identification.title, answer.identification.play_offset_ms) == (
        "Dogs",
        8000,
    )


def test_an_acceptance_recording_no_offset_takes_the_first_ranked() -> None:
    lines = read(*identify(20.0, acr("Mama Bling", 3000)))
    accepted = accepted_line(21.0, "A1", 0, 0)
    del accepted["play_offset_ms"], accepted["clip_end_ms"]
    lines += read(accepted)

    (answer,) = answers(lines)

    assert answer.identification is not None
    assert answer.identification.title == "Mama Bling"


def test_a_fingerprint_times_the_start_against_the_clip_it_measured() -> None:
    (answer,) = answers(
        read(*identify(20.0, acr("Mama Bling", 3000, clip_end_ms=5000)))
    )
    assert fingerprinted_start(answer) == 10.0 + 5.0 - 3.0


def test_a_stretched_clip_times_the_start_in_the_audio_it_was_made_from() -> None:
    stretch = 1.005
    request, returned = identify(
        20.0,
        acr("Mama Bling", round(3000 * stretch), clip_end_ms=round(5000 * stretch)),
    )
    stretched_request = {**request, "stretch": stretch}

    (answer,) = answers(read(stretched_request, returned))

    assert fingerprinted_start(answer) == pytest.approx(10.0 + 5.0 - 3.0)


def test_an_answer_with_no_offset_times_nothing() -> None:
    (answer,) = answers(read(*identify(20.0, NO_RESULT)))
    assert fingerprinted_start(answer) is None


NO_RESULT = {"status": {"code": 1001}}


def test_attempts_on_one_track_collapse_to_their_median() -> None:
    given_answers = [
        RecordedOutcome(10.0, 20.0, _identification("Mama Bling", 3000), "A1"),
        RecordedOutcome(15.0, 25.0, _identification("Mama Bling", 8200), "A1"),
        RecordedOutcome(20.0, 30.0, _identification("Mama Bling", 13100), "A1"),
    ]
    named, unnamed = measured_starts(given_answers, RELEASE)
    assert named == {"A1": 11.9}
    assert unnamed == []


def test_an_unaccepted_answer_is_named_by_its_title() -> None:
    given_answers = [RecordedOutcome(10.0, 20.0, _identification("dogs", 3000), None)]
    named, _ = measured_starts(given_answers, RELEASE)
    assert named == {"A2": 12.0}


def test_a_title_the_tracklist_lacks_comes_back_unnamed() -> None:
    given_answers = [
        RecordedOutcome(10.0, 20.0, _identification("Hidden Track", 3000), None)
    ]
    named, unnamed = measured_starts(given_answers, RELEASE)
    assert named == {}
    assert unnamed == [(12.0, "Hidden Track")]


def test_a_second_playing_of_the_side_is_left_out() -> None:
    given_answers = [
        RecordedOutcome(10.0, 20.0, _identification("Mama Bling", 3000), "A1"),
        RecordedOutcome(310.0, 320.0, _identification("Mama Bling", 3000), "A1"),
    ]
    named, _ = measured_starts(given_answers, RELEASE)
    assert named == {"A1": 12.0}


def test_a_music_onset_is_walked_back_to_the_last_quiet_block() -> None:
    levels = [-85.0] * 10 + [-30.0] * 10
    lines = read(transition(1.5, "playing"))
    assert music_onsets(lines, 100, levels) == [1.0]


def test_the_noise_floor_is_the_first_transitions() -> None:
    lines = read(
        transition(1.0, "playing", floor=None), transition(2.0, "silence", floor=-84.26)
    )
    assert noise_floor(lines) == -84.3


def read(*raws: dict[str, Any]) -> list[Line]:
    return list(parsed(list(raws)))


def test_no_transition_means_no_floor() -> None:
    assert noise_floor([]) is None


def test_a_fingerprint_names_its_own_track() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0, "A2": 25.0}, [], []) == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(25.0, "A2", StartSource.FINGERPRINT),
        TrackStart(45.0, "A3", StartSource.EXTRAPOLATED),
    ]


def test_an_onset_near_where_the_durations_expect_a_track_is_its_boundary() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0}, [], [5.0, 26.0]) == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(26.0, "A2", StartSource.BOUNDARY),
        TrackStart(46.0, "A3", StartSource.EXTRAPOLATED),
    ]


def test_an_onset_far_from_the_expected_start_is_a_quiet_passage() -> None:
    assert place_tracks(RELEASE, {"A1": 5.0}, [], [5.0, 90.0]) == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(25.0, "A2", StartSource.EXTRAPOLATED),
        TrackStart(45.0, "A3", StartSource.EXTRAPOLATED),
    ]


def test_a_fingerprint_given_another_title_times_the_next_unplaced_track() -> None:
    track_starts = place_tracks(
        RELEASE, {"A1": 5.0, "A2": 25.0}, [(47.5, "Hidden")], []
    )
    assert track_starts[-1] == TrackStart(47.5, "A3", StartSource.UNLISTED)


def test_a_track_with_nothing_to_place_it_is_left_out() -> None:
    assert place_tracks(RELEASE, {}, [], []) == []


def test_a_reviewed_start_outlives_a_guess() -> None:
    track_starts = keep_reviewed_starts(
        previous_example(StartSource.FINGERPRINT, StartSource.MANUAL),
        [
            TrackStart(5.0, "A1", StartSource.FINGERPRINT),
            TrackStart(25.0, "A2", StartSource.BOUNDARY),
        ],
    )
    assert track_starts == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(30.0, "A2", StartSource.MANUAL),
    ]


def test_a_fingerprint_overwrites_a_reviewed_start() -> None:
    track_starts = keep_reviewed_starts(
        previous_example(StartSource.FINGERPRINT, StartSource.MANUAL),
        [
            TrackStart(5.0, "A1", StartSource.FINGERPRINT),
            TrackStart(25.0, "A2", StartSource.FINGERPRINT),
        ],
    )
    assert track_starts == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(25.0, "A2", StartSource.FINGERPRINT),
    ]


def test_an_unlisted_start_leaves_a_reviewed_start_alone() -> None:
    track_starts = keep_reviewed_starts(
        previous_example(StartSource.FINGERPRINT, StartSource.MANUAL),
        [
            TrackStart(5.0, "A1", StartSource.FINGERPRINT),
            TrackStart(25.0, "A2", StartSource.UNLISTED),
        ],
    )
    assert track_starts == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(30.0, "A2", StartSource.MANUAL),
    ]


def test_a_track_this_export_could_not_place_keeps_what_it_had() -> None:
    track_starts = keep_reviewed_starts(
        previous_example(StartSource.FINGERPRINT, StartSource.LEGACY),
        [TrackStart(5.0, "A1", StartSource.FINGERPRINT)],
    )
    assert track_starts == [
        TrackStart(5.0, "A1", StartSource.FINGERPRINT),
        TrackStart(30.0, "A2", StartSource.LEGACY),
    ]


def previous_example(a1: StartSource, a2: StartSource) -> Example:
    return Example(
        release=RELEASE,
        block_ms=100,
        levels=[],
        track_starts=[TrackStart(5.0, "A1", a1), TrackStart(30.0, "A2", a2)],
    )


def test_with_nothing_committed_the_starts_stand() -> None:
    track_starts = [TrackStart(5.0, "A1", StartSource.BOUNDARY)]
    assert keep_reviewed_starts(None, track_starts) == track_starts


def test_an_answer_is_filed_under_the_track_playing_when_the_clip_ended() -> None:
    given_answers = [
        RecordedOutcome(10.0, 20.0, _identification("Mama Bling", 3000), "A1"),
        RecordedOutcome(30.0, 40.0, None, None),
    ]
    truth_identifications = identifications(
        given_answers, RELEASE, [TrackStart(5.0, "A1"), TrackStart(25.0, "A2")]
    )
    assert truth_identifications == [
        (20.0, TruthIdentification(position="A1", confidence=90)),
        (40.0, TruthIdentification(position="A2", recognized=False)),
    ]


def test_only_what_differs_from_the_tracklist_is_recorded() -> None:
    given_answers = [
        RecordedOutcome(10.0, 20.0, _identification("Mama Bling (Live)", 3000), "A1")
    ]
    (truth_identification,) = identifications(
        given_answers, RELEASE, [TrackStart(5.0, "A1")]
    )
    assert truth_identification[1] == TruthIdentification(
        position="A1", title="Mama Bling (Live)", confidence=90
    )


def test_an_answer_before_the_first_track_is_dropped() -> None:
    given_answers = [
        RecordedOutcome(0.0, 2.0, _identification("Mama Bling", 3000), "A1")
    ]
    assert identifications(given_answers, RELEASE, [TrackStart(5.0, "A1")]) == []


def _identification(title: str, play_offset_ms: int) -> Any:
    return identifications_in(acr(title, play_offset_ms))[0]


def test_derive_builds_the_example_a_session_supports() -> None:
    quiet, loud = [-85.0] * 10, [-30.0] * 10
    journal_contents = read_journal(
        [
            release_line(),
            *[
                levels_line(float(second), quiet if second in (1, 2, 24) else loud)
                for second in range(1, 60)
            ],
            transition(2.0, "playing", floor=-84.0),
            *identify(15.0, acr("Mama Bling", 3000, clip_end_ms=5000), accepted="A1"),
            transition(24.0, "playing"),
        ]
    )

    export = derive(journal_contents)

    assert export.example.track_starts == [
        TrackStart(7.0, "A1", StartSource.FINGERPRINT),
        TrackStart(24.0, "A2", StartSource.BOUNDARY),
        TrackStart(44.0, "A3", StartSource.EXTRAPOLATED),
    ]
    assert export.example.noise_floor_dbfs == -84.0
    assert export.example.identifications == [
        (15.0, TruthIdentification(position="A1", confidence=90))
    ]
    assert export.unplaced == ()


def levels_line(t: float, dbfs: list[float], block_ms: int = 100) -> dict[str, Any]:
    return {"t": t, "kind": "levels", "block_ms": block_ms, "dbfs": dbfs}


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


def identify(
    t: float, raw: dict[str, Any], *, accepted: str | None = None, clip_s: float = 10.0
) -> list[dict[str, Any]]:
    raw_lines = [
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
            "kind": "identify.returned",
            "recognized": True,
            "latency_ms": 1000,
            "raw": raw,
        },
    ]
    if accepted is not None:
        raw_lines.append(accepted_line(t + 1.0, accepted, *seeded_from(raw, 0)))
    return raw_lines


def accepted_line(
    t: float, position: str, play_offset_ms: int, clip_end_ms: int
) -> dict[str, Any]:
    return {
        "t": t,
        "kind": "identify.accepted",
        "release_id": RELEASE.discogs_id,
        "artist": RELEASE.artist,
        "position": position,
        "title": "x",
        "confidence": 90,
        "play_offset_ms": play_offset_ms,
        "clip_end_ms": clip_end_ms,
    }


def seeded_from(raw: dict[str, Any], rank: int) -> tuple[int, int]:
    music = raw["metadata"]["music"][rank]
    return music["play_offset_ms"], music["sample_end_time_offset_ms"]


def acr(
    title: str, play_offset_ms: int, clip_end_ms: int | None = 5000, **rest: Any
) -> dict[str, Any]:
    music = {
        "title": title,
        "score": 90,
        "play_offset_ms": play_offset_ms,
        "db_end_time_offset_ms": play_offset_ms,
        "sample_end_time_offset_ms": clip_end_ms,
        "artists": [{"name": "Abhi the Nomad"}],
        "album": {"name": "Marbled"},
        "duration_ms": 20_000,
        **rest,
    }
    return {"status": {"code": 0}, "metadata": {"music": [music]}}


def transition(
    t: float, next_state: str, floor: float | None = -85.0
) -> dict[str, Any]:
    return {
        "t": t,
        "kind": "turntable.transitioned",
        "from_state": "silence",
        "to_state": next_state,
        "level_dbfs": -50.0,
        "floor": floor,
        "rule": "x",
    }


def test_a_fingerprint_with_no_matched_region_is_timed_from_the_clips_end() -> None:
    (answer,) = answers(
        read(*identify(20.0, acr("Mama Bling", 3000, clip_end_ms=None)))
    )
    assert fingerprinted_start(answer) == 20.0 - 3.0


def test_a_held_identification_accepted_later_goes_to_its_own_answer() -> None:
    lines = read(
        *identify(20.0, acr("Mama Bling", 3000)),
        *identify(40.0, acr("Dogs", 8000)),
        accepted_line(45.0, "A1", 3000, 5000),
    )

    held, later = answers(lines)

    assert held.position == "A1"
    assert later.position is None
    assert later.identification is not None
    assert later.identification.title == "Dogs"


def test_an_acceptance_of_an_outcome_with_no_request_changes_no_answer() -> None:
    _, outcome = identify(40.0, acr("Dogs", 8000))
    lines = read(
        *identify(20.0, acr("Mama Bling", 3000), accepted="A1"),
        outcome,
        accepted_line(41.0, "A2", 8000, 5000),
    )

    (answer,) = answers(lines)

    assert answer.position == "A1"
    assert answer.identification is not None
    assert answer.identification.title == "Mama Bling"


def test_a_side_starts_at_the_first_onset_after_the_one_before_it_ends() -> None:
    track_starts = place_tracks(SIDES, {"A1": 0.0, "B2": 80.0}, [], [0.0, 60.0])
    assert track_starts == [
        TrackStart(0.0, "A1", StartSource.FINGERPRINT),
        TrackStart(60.0, "B1", StartSource.BOUNDARY),
        TrackStart(80.0, "B2", StartSource.FINGERPRINT),
    ]


def test_sides_are_placed_in_the_order_they_were_played() -> None:
    track_starts = place_tracks(SIDES, {"A1": 100.0, "B2": 20.0}, [], [0.0, 100.0])
    assert track_starts == [
        TrackStart(0.0, "B1", StartSource.BOUNDARY),
        TrackStart(20.0, "B2", StartSource.FINGERPRINT),
        TrackStart(100.0, "A1", StartSource.FINGERPRINT),
    ]


SIDES = Release(
    discogs_id=1,
    title="Marbled",
    artist="Abhi the Nomad",
    tracks=(
        Track("A1", "Mama Bling", 20_000),
        Track("B1", "Dogs", 20_000),
        Track("B2", "Marbled", 20_000),
    ),
)


def test_an_onset_at_the_traces_first_block_is_at_zero() -> None:
    levels = [-30.0] * 10
    lines = read(transition(0.5, "playing"))
    assert music_onsets(lines, 100, levels) == [0.0]


def test_two_pressings_of_one_record_are_one_record_played() -> None:
    other_pressing = Release(
        discogs_id=2, title=RELEASE.title, artist=RELEASE.artist, tracks=RELEASE.tracks
    )
    lines = read(
        release_line(),
        release_line(other_pressing),
        accepted_line(10.0, "A1", 3000, 5000),
        {**accepted_line(30.0, "A2", 3000, 5000), "release_id": 2},
    )
    assert played_release(lines) == other_pressing


def test_a_reviewed_start_the_tracklist_lacks_stops_the_export() -> None:
    journal_contents = read_journal(
        [release_line(), levels_line(1.0, [-30.0] * 10), transition(0.5, "playing")]
    )
    renumbered = Release(
        discogs_id=1,
        title=RELEASE.title,
        artist=RELEASE.artist,
        tracks=(Track("1", "Mama Bling", 20_000),),
    )
    previous = Example(
        release=renumbered,
        block_ms=100,
        levels=[],
        track_starts=[TrackStart(5.0, "1", StartSource.MANUAL)],
    )
    with pytest.raises(ValueError, match="track starts at 1"):
        derive(journal_contents, previous)
