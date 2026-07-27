"""Replay an example through the *real* pipeline with only the edges stubbed.

An example (``examples/<album>/data.json``) carries a level trace, the release
tracklist, and ground-truth track start times. Rather than reimplement the
analysis loop, this drives the production :meth:`Orchestrator.run` and stubs
only what can't run in a test: a virtual clock (``time`` in the orchestrator),
the audio→level seam (``rms_dbfs`` returns the recorded level for the current
virtual moment), the audio source (a dummy — its frames only feed the stubbed
``rms_dbfs`` and the ACR stub), ACR itself (returns the ground truth), and the
Discogs fetch (the release is built from the example, normalized as production
would). So the loop, state machine, tracker, and identify logic under test are
exactly production's.
"""

from __future__ import annotations

from unittest import mock

import numpy as np

import record_keeper.orchestrator as _orchestrator
from record_keeper.catalog.discogs import Collection, _normalize_artist
from record_keeper.catalog.tracklist import build_tracks
from record_keeper.config import Config
from record_keeper.models import Identification, Release
from record_keeper.notify.events import EventDispatcher
from record_keeper.orchestrator import Orchestrator


def release_from_data(data: dict) -> Release:
    release = data["release"]
    return Release(
        discogs_id=release["discogs_id"],
        title=release["title"],
        # The real fetch normalizes the artist (drops Discogs's "(15)"
        # disambiguation); mirror it so the replay matches production.
        artist=_normalize_artist(release["artist"]),
        tracks=build_tracks(release["tracklist"]),
    )


def _truth_at(track_starts: list, t: float):
    current = None
    for start, position in track_starts:
        if t >= start:
            current = (start, position)
    return current


class _TruthAcr:
    """Returns what ACR would hear at the current virtual time.

    Real sessions include ACR failures, which an example can script:
    ``no_match`` lists 1-based call numbers that return nothing, ``scores``
    overrides the score per call number, ``durations`` (by position)
    supplies the recording lengths ACR reports, needed when the Discogs
    tracklist has none because the tracker then adopts ACR's duration, and
    ``titles`` (by position) overrides the reported title, e.g. ACR
    dropping a "(Intro)" qualifier.
    """

    def __init__(
        self,
        clock: dict,
        release: Release,
        track_starts: list,
        *,
        no_match: set[int] = frozenset(),
        scores: dict[int, float] | None = None,
        durations: dict[str, int] | None = None,
        titles: dict[str, str] | None = None,
    ):
        self._clock = clock
        self._release = release
        self._track_starts = track_starts
        self._no_match = no_match
        self._scores = scores or {}
        self._durations = durations or {}
        self._titles = titles or {}
        self.calls = 0

    def identify(self, wav: bytes) -> Identification | None:
        self.calls += 1
        if self.calls in self._no_match:
            return None
        truth = _truth_at(self._track_starts, self._clock["now"])
        if truth is None:
            return None
        start, position = truth
        track = next(t for t in self._release.tracks if t.position == position)
        return Identification(
            title=self._titles.get(position, track.title),
            artist=self._release.artist,
            album=self._release.title,
            acrid=f"sim-{position}",
            duration_ms=self._durations.get(position, track.duration_ms),
            play_offset_ms=int((self._clock["now"] - start) * 1000),
            score=self._scores.get(self.calls, 95),
        )


class _CapturingSink:
    def __init__(self, clock: dict):
        self._clock = clock
        self.events: list[dict] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def handle(self, event, previous) -> None:
        entry = {"t": round(self._clock["now"], 1), "event": event.state.value}
        if event.now_playing:
            entry["track"] = event.now_playing["track_position"]
            entry["title"] = event.now_playing["track_title"]
        self.events.append(entry)


def drive(data: dict, make_sink, *, durations=None):
    """Replay an example through :meth:`Orchestrator.run`, into ``make_sink``.

    Returns ``(sink, acr, machine)`` once the level trace is exhausted.
    """
    release = release_from_data(data)
    clock = {"now": 0.0}
    levels = data["levels"]
    block_s = data["block_ms"] / 1000.0
    acr = _TruthAcr(
        clock,
        release,
        data["track_starts"],
        no_match=set(data.get("acr_no_match", ())),
        scores={int(k): v for k, v in data.get("acr_scores", {}).items()},
        durations=data.get("acr_durations", {}),
        titles=data.get("acr_titles", {}),
    )
    sink = make_sink(clock)

    def _index() -> int:
        return min(int(round(clock["now"] / block_s)), len(levels) - 1)

    class _LevelSource:
        sample_rate = 44100
        channels = 2
        stalled = False

        def __init__(self):
            self.finished = False

        def start(self):
            pass

        def stop(self):
            pass

        def read_latest(self, frames):
            # The recorded levels drive band_rms_dbfs (stubbed); the frame only has
            # to exist. Exhaust the source once the last level is reached.
            if _index() >= len(levels) - 1:
                self.finished = True
            return np.zeros((max(1, frames), self.channels), dtype=np.int16)

        def read_seconds(self, seconds):
            return np.zeros((10, self.channels), dtype=np.int16)  # ACR stub ignores it

    orchestrator = Orchestrator(
        Config(),
        _LevelSource(),
        Collection([release]),
        acr,
        EventDispatcher([sink]),
        durations=durations,
    )

    # The loop sleeps once per block, so count sleeps and set the clock to an
    # exact multiple — accumulating 0.1s drifts and shifts rounded event times.
    ticks = {"n": 0}

    def _sleep(_dt):
        ticks["n"] += 1
        clock["now"] = ticks["n"] * block_s

    fake_time = mock.Mock()
    fake_time.monotonic.side_effect = lambda: clock["now"]
    fake_time.sleep.side_effect = _sleep
    with (
        mock.patch.object(_orchestrator, "time", fake_time),
        mock.patch.object(
            _orchestrator, "band_rms_dbfs", lambda frame, rate: levels[_index()]
        ),
    ):
        orchestrator.run()

    return sink, acr, orchestrator._machine


def simulate(data: dict, *, durations=None) -> dict:
    """Run one example through the pipeline; return its observable output."""
    sink, acr, machine = drive(data, _CapturingSink, durations=durations)
    return {
        "events": sink.events,
        "acr_calls": acr.calls,
        "final_state": machine.state.value,
    }
