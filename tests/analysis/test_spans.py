"""Timing a track: which anchors are trusted, and which spans are kept."""

from dataclasses import dataclass

from record_keeper.analysis.spans import DurationObserver
from record_keeper.analysis.tracker import NowPlaying
from record_keeper.catalog.collection import InMemoryCollection
from record_keeper.catalog.release import Release, Track

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", side="A", index=1, title="One", duration_ms=200_000),
        Track(position="A2", side="A", index=2, title="Two", duration_ms=200_000),
    ),
)


@dataclass
class _Observation:
    release_id: int
    position: str
    observed_ms: int


class _RecordingCollection(InMemoryCollection):
    """Captures what the recorder decided a track's duration was."""

    def __init__(self) -> None:
        super().__init__([RELEASE])
        self.observed: list[_Observation] = []

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        self.observed.append(_Observation(release_id, position, observed_ms))


def _playing(
    index: int = 1, *, started_at: float = 0.0, anchored: bool = True
) -> NowPlaying:
    return NowPlaying(
        release=RELEASE,
        track=RELEASE.tracks[index - 1],
        started_at=started_at,
        fingerprint_id="x" if anchored else None,
    )


def _observer() -> tuple[DurationObserver, _RecordingCollection]:
    collection = _RecordingCollection()
    return DurationObserver(collection), collection


def test_a_fingerprinted_span_is_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(210.0)

    assert collection.observed == [_Observation(1, "A1", 200_000)]


def test_a_span_the_playhead_never_anchored_is_not_observed() -> None:
    # A local advance's start is the moment a resume was detected, which is as
    # early or late as the gap rules happened to be.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.finish_at(210.0)

    assert collection.observed == []


def test_a_dropped_span_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.discard()
    observer.finish_at(210.0)

    assert collection.observed == []


def test_a_span_with_no_end_anchor_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(None)

    assert collection.observed == []


def test_an_implausibly_short_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(35.0)  # 25 s, under the 30 s floor

    assert collection.observed == []


def test_an_implausibly_long_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=0.0))
    observer.finish_at(41.0 * 60.0)  # past the 40 min ceiling

    assert collection.observed == []


def test_a_reseed_sharpens_a_locally_advanced_anchor() -> None:
    # The advance guessed the start; a fingerprint then placed it against the
    # audio, close enough that it is the same track start.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.reanchor(_playing(started_at=13.0))
    observer.finish_at(213.0)

    assert collection.observed == [_Observation(1, "A1", 200_000)]


def test_a_drifted_reseed_disqualifies_the_span() -> None:
    # More than the drift bound apart: one of the two anchors is a capped or
    # wrong-edit play offset, so nothing the span measures can be trusted.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.reanchor(_playing(started_at=40.0))
    observer.finish_at(240.0)

    assert collection.observed == []


def test_beginning_with_nothing_playing_measures_nothing() -> None:
    observer, collection = _observer()
    observer.start(None)
    observer.finish_at(210.0)

    assert collection.observed == []
