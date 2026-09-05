"""Timing a track: which anchors are trusted, and which spans are kept."""

from dataclasses import dataclass, replace

from now_spinning.analyze.playhead import NowPlaying
from now_spinning.analyze.spans import DurationObserver
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track, TrackRef

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", index=1, title="One", duration_ms=200_000),
        Track(position="A2", index=2, title="Two", duration_ms=200_000),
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
    index: int = 1,
    *,
    started_at: float = 0.0,
    anchored: bool = True,
    duration_ms: int | None = 200_000,
    duration_seeded: bool = False,
) -> NowPlaying:
    track = RELEASE.tracks[index - 1]
    if duration_ms != track.duration_ms:
        track = replace(track, duration_ms=duration_ms)
    return NowPlaying(
        release=RELEASE,
        track=track,
        started_at=started_at,
        fingerprint_id="x" if anchored else None,
        duration_seeded=duration_seeded,
    )


def _at(index: int) -> TrackRef:
    """Where the playhead sits once it holds ``index``."""
    return RELEASE.ref(RELEASE.tracks[index - 1])


def _observer() -> tuple[DurationObserver, _RecordingCollection]:
    collection = _RecordingCollection()
    return DurationObserver(collection), collection


def test_a_fingerprinted_span_is_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(210.0, _at(2))

    assert collection.observed == [_Observation(1, "A1", 200_000)]


def test_a_span_the_playhead_never_anchored_is_not_observed() -> None:
    # A local advance's start is the moment a resume was detected, which is as
    # early or late as the gap rules happened to be.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.finish_at(210.0, _at(2))

    assert collection.observed == []


def test_a_dropped_span_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.discard()
    observer.finish_at(210.0, _at(2))

    assert collection.observed == []


def test_a_span_with_no_end_anchor_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(None, _at(2))

    assert collection.observed == []


def test_an_implausibly_short_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.finish_at(35.0, _at(2))  # 25 s, under the 30 s floor

    assert collection.observed == []


def test_a_span_as_short_as_the_tracklist_says_is_observed() -> None:
    """The floor is for a track nothing vouches for. A tracklist listing a
    22-second intro vouches for a 22-second measurement of it."""
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, duration_ms=22_000))
    observer.finish_at(32.5, _at(2))

    assert [o.observed_ms for o in collection.observed] == [22_500]


def test_a_span_far_shorter_than_the_tracklist_says_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, duration_ms=22_000))
    observer.finish_at(20.0, _at(2))  # 10 s, under half the published 22 s

    assert collection.observed == []


def test_a_seeded_duration_does_not_lower_the_floor() -> None:
    """The identification may have matched a different edit, so what it
    says the track runs vouches for nothing."""
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, duration_ms=22_000, duration_seeded=True))
    observer.finish_at(32.5, _at(2))

    assert collection.observed == []


def test_an_implausibly_long_span_is_discarded() -> None:
    observer, collection = _observer()
    observer.start(_playing(started_at=0.0))
    observer.finish_at(41.0 * 60.0, _at(2))  # past the 40 min ceiling

    assert collection.observed == []


def test_a_reseed_sharpens_a_locally_advanced_anchor() -> None:
    # The advance guessed the start; a fingerprint then placed it against the
    # audio, close enough that it is the same track start.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0, anchored=False))
    observer.reanchor(_playing(started_at=13.0))
    observer.finish_at(213.0, _at(2))

    assert collection.observed == [_Observation(1, "A1", 200_000)]


def test_a_drifted_reseed_disqualifies_the_span() -> None:
    # More than the drift bound apart: one of the two anchors is a capped or
    # wrong-edit play offset, so nothing the span measures can be trusted.
    observer, collection = _observer()
    observer.start(_playing(started_at=10.0))
    observer.reanchor(_playing(started_at=40.0))
    observer.finish_at(240.0, _at(2))

    assert collection.observed == []


def test_beginning_with_nothing_playing_measures_nothing() -> None:
    observer, collection = _observer()
    observer.start(None)
    observer.finish_at(210.0, _at(2))

    assert collection.observed == []


def test_a_span_closed_by_a_track_further_on_is_not_observed() -> None:
    # A real side: three sung tracks matched nothing, so the playhead jumped
    # A6 to A3 to A5 to A7 and each span measured the tracks between as well
    # as its own, at two to five times their real length.
    three = Release(
        discogs_id=1,
        title="Album",
        artist="Artist",
        tracks=(*RELEASE.tracks, Track(position="A3", index=3, title="Three")),
    )
    observer, collection = _observer()
    observer.start(
        NowPlaying(
            release=three, track=three.tracks[0], started_at=10.0, fingerprint_id="x"
        )
    )
    observer.finish_at(210.0, three.ref(three.tracks[2]))

    assert collection.observed == []


def test_a_span_closed_by_a_track_behind_it_is_not_observed() -> None:
    observer, collection = _observer()
    observer.start(_playing(index=2, started_at=10.0))
    observer.finish_at(210.0, _at(1))

    assert collection.observed == []
