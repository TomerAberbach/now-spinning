from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.analyze.duration_observer import DurationObserver
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track, TrackRef
from now_spinning.journal.reader import of_kind


def test_a_fingerprinted_span_is_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(210.0, _at(2))

    assert collection.observations == [_Observation(1, "A1", 200_000)]


@pytest.mark.parametrize(
    ("music_since", "observed_ms"), [(13.0, 197_000), (40.0, 200_000)]
)
def test_a_span_starts_at_the_music_its_anchor_led_in_to(
    music_since: float, observed_ms: int
) -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0), music_since=music_since)

    observer.finish_at(210.0, _at(2))

    assert [observation.observed_ms for observation in collection.observations] == [
        observed_ms
    ]


def test_a_reanchor_starts_the_span_at_the_music_its_anchor_led_in_to() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False), music_since=14.0)

    observer.reanchor(_playing(started_at=11.0))
    observer.finish_at(214.0, _at(2))

    assert [observation.observed_ms for observation in collection.observations] == [
        200_000
    ]


def test_a_span_the_playhead_never_anchored_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.finish_at(210.0, _at(2))

    assert collection.observations == []


def test_a_dropped_span_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.discard()
    observer.finish_at(210.0, _at(2))

    assert collection.observations == []


def test_an_implausibly_short_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(35.0, _at(2))  # 25 s, under the 30 s plausibility floor

    assert collection.observations == []


def test_a_span_as_short_as_the_tracklist_says_is_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, duration_ms=22_000))
    observer.finish_at(32.5, _at(2))

    assert [o.observed_ms for o in collection.observations] == [22_500]


def test_a_span_far_shorter_than_the_tracklist_says_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, duration_ms=22_000))
    observer.finish_at(20.0, _at(2))  # 10 s, under half the published 22 s

    assert collection.observations == []


def test_a_seeded_duration_does_not_lower_the_floor() -> None:
    observer, collection = _observer()
    observer.start(
        _playing(started_at=10.0, duration_ms=None, seeded_duration_ms=22_000)
    )
    observer.finish_at(32.5, _at(2))

    assert collection.observations == []


def test_an_implausibly_long_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=0.0))
    observer.finish_at(41.0 * 60.0, _at(2))  # past the 40 min ceiling

    assert collection.observations == []


def test_a_reseed_sharpens_a_locally_advanced_anchor() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.reanchor(_playing(started_at=13.0))  # 3 s off, within the 10 s drift bound
    observer.finish_at(213.0, _at(2))

    assert collection.observations == [_Observation(1, "A1", 200_000)]


def test_a_drifted_reseed_disqualifies_the_span() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.reanchor(_playing(started_at=40.0))  # 30 s off, past the 10 s drift bound
    observer.finish_at(240.0, _at(2))

    assert collection.observations == []


def test_beginning_with_nothing_playing_measures_nothing() -> None:
    observer, collection = _observer()
    observer.start(None)
    observer.finish_at(210.0, _at(2))

    assert collection.observations == []


def test_a_span_closed_by_a_track_further_on_is_not_observed() -> None:
    three_track_release = Release(
        discogs_id=1,
        title="AlbumSession",
        artist="Artist",
        tracks=(*RELEASE.tracks, Track(position="A3", title="Three")),
    )
    observer, collection = _observer()
    observer.start(
        NowPlaying(
            release=three_track_release,
            track=three_track_release.tracks[0],
            started_at=10.0,
            fingerprint_id="x",
        )
    )
    observer.finish_at(
        210.0, three_track_release.track_ref(three_track_release.tracks[2])
    )

    assert collection.observations == []


def test_a_span_closed_by_a_track_behind_it_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(index=2, started_at=10.0))
    observer.finish_at(210.0, _at(1))

    assert collection.observations == []


def test_a_side_s_last_track_is_not_observed_however_it_closes() -> None:
    two_sided = Release(
        discogs_id=1,
        title="AlbumSession",
        artist="Artist",
        tracks=(*RELEASE.tracks, Track(position="B1", title="Three")),
    )
    observer, collection = _observer()
    observer.start(
        NowPlaying(
            release=two_sided,
            track=two_sided.tracks[1],
            started_at=10.0,
            fingerprint_id="x",
        )
    )

    observer.finish_at(210.0, two_sided.track_ref(two_sided.tracks[2]))

    assert collection.observations == []


def test_a_side_s_last_track_dropped_at_a_stop_is_discarded_as_last_of_side(
    journal_file: Path,
) -> None:
    observer, _ = _observer()
    observer.start(_playing(index=2, started_at=10.0))

    observer.discard()

    journal.close()

    (discarded,) = of_kind(journal_file, "duration.discarded")
    assert discarded["reason"] == "last_of_side"


def test_an_observed_span_is_journaled_with_where_it_began_and_closed(
    journal_file: Path,
) -> None:
    observer, _ = _observer()
    observer.start(_playing(started_at=10.0))

    observer.finish_at(210.0, _at(2))

    journal.close()
    (observed,) = of_kind(journal_file, "duration.observed")
    assert (observed["started_t"], observed["ended_t"]) == (
        journal.elapsed(10.0),
        journal.elapsed(210.0),
    )


def test_a_span_closed_by_an_anchor_before_its_quiet_is_discarded() -> None:
    # The next track's identification matched an edit with a longer intro,
    # so its offset places the start while this track was still playing.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(190.0, _at(2), quiet_at=210.0)

    assert collection.observations == []


def test_an_anchor_within_noise_of_the_quiet_still_closes_the_span() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(205.0, _at(2), quiet_at=210.0)

    assert collection.observations == [_Observation(1, "A1", 195_000)]


def _at(index: int) -> TrackRef:
    return RELEASE.track_ref(RELEASE.tracks[index - 1])


def test_a_span_anchored_before_the_quiet_before_it_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(index=2, started_at=190.0), quiet_before_at=210.0)
    observer.finish_at(400.0, None)

    assert collection.observations == []


def test_a_reseed_before_the_quiet_before_it_does_not_anchor_the_span() -> None:
    observer, collection = _observer()
    observer.start(_playing(index=2, started_at=190.0), quiet_before_at=210.0)
    observer.reanchor(_playing(index=2, started_at=192.0))
    observer.finish_at(400.0, None)

    assert collection.observations == []


class _RecordingCollection(InMemoryCollection):
    def __init__(self) -> None:
        super().__init__([RELEASE])
        self.observations: list[_Observation] = []

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        self.observations.append(_Observation(release_id, position, observed_ms))


@dataclass
class _Observation:
    release_id: int
    position: str
    observed_ms: int


def _observer() -> tuple[DurationObserver, _RecordingCollection]:
    collection = _RecordingCollection()
    return DurationObserver(collection), collection


def _playing(
    index: int = 1,
    *,
    started_at: float = 0.0,
    anchored: bool = True,
    duration_ms: int | None = 200_000,
    seeded_duration_ms: int | None = None,
) -> NowPlaying:
    track = RELEASE.tracks[index - 1]
    if duration_ms != track.duration_ms:
        track = replace(track, duration_ms=duration_ms)
    return NowPlaying(
        release=RELEASE,
        track=track,
        started_at=started_at,
        fingerprint_id="x" if anchored else None,
        seeded_duration_ms=seeded_duration_ms,
    )


RELEASE = Release(
    discogs_id=1,
    title="AlbumSession",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
    ),
)
