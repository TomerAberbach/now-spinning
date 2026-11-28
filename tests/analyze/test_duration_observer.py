from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.analyze.duration_observer import DurationObserver
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.journal.reader import of_kind


def test_a_fingerprinted_span_is_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    _next_track_began(observer, 210.0)

    assert collection.observations == [_Observation(1, "A1", 200_000)]


@pytest.mark.parametrize(
    ("music_since", "observed_ms"), [(13.0, 197_000), (40.0, 200_000)]
)
def test_a_span_starts_at_the_music_its_anchor_led_in_to(
    music_since: float, observed_ms: int
) -> None:
    observer, collection = _observer()
    observer.track_began(
        _playing(started_at=10.0), silence_at=None, music_since=music_since
    )

    _next_track_began(observer, 210.0)

    assert [observation.observed_ms for observation in collection.observations] == [
        observed_ms
    ]


def test_a_reanchor_starts_the_span_at_the_music_its_anchor_led_in_to() -> None:
    observer, collection = _observer()
    observer.track_began(
        _playing(started_at=10.0, anchored=False), silence_at=None, music_since=14.0
    )

    observer.reanchor(_playing(started_at=11.0))
    _next_track_began(observer, 214.0)

    assert [observation.observed_ms for observation in collection.observations] == [
        200_000
    ]


def test_a_span_the_playhead_never_anchored_is_not_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0, anchored=False), silence_at=None)
    _next_track_began(observer, 210.0)

    assert collection.observations == []


def test_a_discarded_span_is_not_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    observer.discard()
    _next_track_began(observer, 210.0)

    assert collection.observations == []


def test_an_implausibly_short_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    _next_track_began(observer, 35.0)  # 25 s, under the 30 s plausibility floor

    assert collection.observations == []


def test_a_span_as_short_as_the_tracklist_says_is_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0, duration_ms=22_000), silence_at=None)
    _next_track_began(observer, 32.5)

    assert [o.observed_ms for o in collection.observations] == [22_500]


def test_a_span_far_shorter_than_the_tracklist_says_is_discarded() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0, duration_ms=22_000), silence_at=None)
    _next_track_began(observer, 20.0)  # 10 s, under half the published 22 s

    assert collection.observations == []


def test_a_seeded_duration_does_not_lower_the_floor() -> None:
    observer, collection = _observer()
    observer.track_began(
        _playing(started_at=10.0, duration_ms=None, seeded_duration_ms=22_000),
        silence_at=None,
    )
    _next_track_began(observer, 32.5)

    assert collection.observations == []


def test_an_implausibly_long_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=0.0), silence_at=None)
    _next_track_began(observer, 41.0 * 60.0)  # past the 40 min ceiling

    assert collection.observations == []


def test_a_reseed_sharpens_a_locally_advanced_anchor() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0, anchored=False), silence_at=None)
    observer.reanchor(_playing(started_at=13.0))  # 3 s off, within the 10 s drift bound
    _next_track_began(observer, 213.0)

    assert collection.observations == [_Observation(1, "A1", 200_000)]


def test_a_drifted_reseed_disqualifies_the_span() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    observer.reanchor(_playing(started_at=40.0))  # 30 s off, past the 10 s drift bound
    _next_track_began(observer, 240.0)

    assert collection.observations == []


def test_a_span_closed_by_a_track_further_on_is_not_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    observer.track_began(_playing(index=3, started_at=210.0), silence_at=None)

    assert collection.observations == []


def test_a_span_closed_by_a_track_behind_it_is_not_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(index=2, started_at=10.0), silence_at=None)
    observer.track_began(_playing(index=1, started_at=210.0), silence_at=None)

    assert collection.observations == []


def test_a_side_s_last_track_is_not_observed_however_it_closes() -> None:
    two_sided = Release(
        discogs_id=1,
        title="Title",
        artist="Artist",
        tracks=(*RELEASE.tracks, Track(position="B1", title="Four")),
    )
    observer, collection = _observer()
    observer.track_began(
        NowPlaying(
            release=two_sided,
            track=two_sided.tracks[2],
            started_at=10.0,
            fingerprint_id="x",
        ),
        silence_at=None,
    )

    observer.track_began(
        NowPlaying(
            release=two_sided,
            track=two_sided.tracks[3],
            started_at=210.0,
            fingerprint_id="x",
        ),
        silence_at=None,
    )

    assert collection.observations == []


def test_a_side_s_last_track_ended_by_a_stop_is_discarded_as_last_of_side(
    journal_file: Path,
) -> None:
    observer, _ = _observer()
    observer.track_began(_playing(index=3, started_at=10.0), silence_at=None)

    observer.discard()

    journal.close()

    (discarded,) = of_kind(journal_file, "duration.discarded")
    assert discarded["reason"] == "last_of_side"


def test_an_observed_span_is_journaled_with_where_it_began_and_closed(
    journal_file: Path,
) -> None:
    observer, _ = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)

    _next_track_began(observer, 210.0)

    journal.close()
    (observed,) = of_kind(journal_file, "duration.observed")
    assert (observed["started_t"], observed["ended_t"]) == (
        journal.elapsed(10.0),
        journal.elapsed(210.0),
    )


def test_a_span_closed_by_an_anchor_before_its_silence_is_discarded() -> None:
    # The next track's identification matched an edit with a longer intro,
    # so its offset places the start while this track was still playing.
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    _next_track_began(observer, 190.0, silence_at=210.0)

    assert collection.observations == []


def test_an_anchor_within_noise_of_the_silence_still_closes_the_span() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(started_at=10.0), silence_at=None)
    _next_track_began(observer, 205.0, silence_at=210.0)

    assert collection.observations == [_Observation(1, "A1", 195_000)]


def test_a_span_anchored_before_the_silence_before_it_is_not_observed() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(index=2, started_at=190.0), silence_at=210.0)
    observer.track_began(_playing(index=3, started_at=400.0), silence_at=None)

    assert collection.observations == []


def test_a_reseed_before_the_silence_before_it_does_not_anchor_the_span() -> None:
    observer, collection = _observer()
    observer.track_began(_playing(index=2, started_at=190.0), silence_at=210.0)
    observer.reanchor(_playing(index=2, started_at=192.0))
    observer.track_began(_playing(index=3, started_at=400.0), silence_at=None)

    assert collection.observations == []


class _ObservingCollection(InMemoryCollection):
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


def _observer() -> tuple[DurationObserver, _ObservingCollection]:
    collection = _ObservingCollection()
    return DurationObserver(collection), collection


def _next_track_began(
    observer: DurationObserver, started_at: float, *, silence_at: float | None = None
) -> None:
    observer.track_began(
        _playing(index=2, started_at=started_at), silence_at=silence_at
    )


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
    title="Title",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
        Track(position="A3", title="Three", duration_ms=200_000),
    ),
)
