"""Replay an example snapshot through the real pipeline with a virtual clock.

An example (``examples/<album>/data.json``) carries a level trace, the release
tracklist, and ground-truth track start times. The simulator drives the real
Orchestrator/StateMachine/Tracker over the levels; a stub ACR returns whatever
plays at the virtual time, and network enrichment stays off. The output is the
webhook event sequence plus the ACR call count, everything an ``expected.json``
asserts on.
"""

from __future__ import annotations

import numpy as np

from record_keeper.catalog.discogs import Collection
from record_keeper.catalog.tracklist import build_tracks
from record_keeper.config import Config
from record_keeper.models import Identification, Release
from record_keeper.notify.events import EventDispatcher
from record_keeper.orchestrator import _FLOOR_LEARN_STATES, Orchestrator


def release_from_data(data: dict) -> Release:
    release = data["release"]
    return Release(
        discogs_id=release["discogs_id"],
        title=release["title"],
        artist=release["artist"],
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


class _SilentSource:
    sample_rate = 44100
    channels = 2
    finished = False

    def read_seconds(self, seconds: float) -> np.ndarray:
        return np.zeros((10, 2), dtype=np.int16)  # the ACR stub ignores audio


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


def simulate(data: dict, *, durations=None) -> dict:
    """Run one example through the pipeline; return its observable output."""
    release = release_from_data(data)
    clock = {"now": 0.0}
    acr = _TruthAcr(
        clock,
        release,
        data["track_starts"],
        no_match=set(data.get("acr_no_match", ())),
        scores={int(k): v for k, v in data.get("acr_scores", {}).items()},
        durations=data.get("acr_durations", {}),
        titles=data.get("acr_titles", {}),
    )
    sink = _CapturingSink(clock)
    orchestrator = Orchestrator(
        Config(),
        _SilentSource(),
        Collection([release]),
        acr,
        EventDispatcher([sink]),
        durations=durations,
    )
    machine = orchestrator._machine
    floor_tracker = orchestrator._floor
    block_s = data["block_ms"] / 1000.0
    for i, level in enumerate(data["levels"]):
        t = i * block_s
        clock["now"] = t
        if machine.state in _FLOOR_LEARN_STATES:
            floor = floor_tracker.update(level)
        else:
            floor = floor_tracker.floor_dbfs
        transition = machine.step(
            level,
            floor,
            t,
            at_end_of_side=orchestrator._tracker.at_end_of_side(now=t),
            near_track_end=orchestrator._tracker.near_track_end(now=t),
        )
        if transition is not None:
            orchestrator._handle(transition, t)
        orchestrator._poll_identify(t)
        orchestrator._check_overrun(t)
        orchestrator._poll_run_out(t)

    return {
        "events": sink.events,
        "acr_calls": acr.calls,
        "final_state": machine.state.value,
    }
