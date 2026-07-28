"""Replay an example through the *real* pipeline with only the edges stubbed.

An example (``examples/<album>/data.jsonl``) is a journal: the release's
tracklist, the level trace, and the ground-truth track starts the journal
itself cannot hold (see journal.md). Rather than reimplement the analysis
loop, this drives the production :meth:`Orchestrator.run` and stubs only what
can't run in a test: a virtual clock (``time`` in the orchestrator), the
audio→level seam (``rms_dbfs`` returns the recorded level for the current
virtual moment), the audio source (a dummy — its frames only feed the stubbed
``rms_dbfs`` and the ACR stub), ACR itself (returns the ground truth), and the
Discogs fetch (the release comes from the example). So the loop, state
machine, tracker, and identify logic under test are exactly production's.

The replay uses current ``Config()`` defaults, never the config recorded on an
example's ``session.started``: a threshold change has to show up as an
``expected.json`` diff, which is what these examples are for.
"""

from __future__ import annotations

from unittest import mock

import numpy as np

import record_keeper.orchestrator as _orchestrator
from record_keeper.catalog.discogs import Collection
from record_keeper.config import Config
from record_keeper.journal.fixture import Fixture, TruthAcr
from record_keeper.models import Identification
from record_keeper.notify.events import EventDispatcher
from record_keeper.orchestrator import Orchestrator


def _truth_at(track_starts: list, t: float):
    current = None
    for start, position in track_starts:
        if t >= start:
            current = (start, position)
    return current


class _TruthAcr:
    """Answers as ACR answered, about whatever is playing at the virtual time.

    The example records everything ACR said (``truth.acr``): its scores, the
    albums it named, the recording lengths a tracklist lacks, the titles that
    differ, and the asks it matched nothing at all. Those are replayed in the
    order they were said, per track — a track ACR was asked about three times
    answers the first ask as it answered the first, and a fourth ask keeps the
    last answer. What is *not* recorded is the play offset: it is recomputed
    from the virtual clock, so an example stays coherent when a timing change
    moves when the pipeline asks.

    Only a track the session never asked about has no recorded answer, and
    that alone is invented: a confident match built from the tracklist, which
    is what ACR would almost certainly have said had anything asked.

    ``acr_no_match`` and ``acr_scores`` are keyed by call number instead of by
    track: they are not recorded from a session but injected by a test, to
    exercise recovery paths a session didn't happen to exercise.
    """

    # A recorded session never replays a cool-off: the real client's refusals
    # aren't part of what an example captures.
    cool_off_remaining_s = 0

    _UNRECORDED_SCORE = 95

    def __init__(self, clock: dict, fixture: Fixture):
        self._clock = clock
        self._fixture = fixture
        self._asked: dict[str, int] = {}
        self.calls = 0

    def _answer(self, position: str) -> TruthAcr | None:
        """The recorded answer to this ask about ``position``, if any."""
        recorded = self._fixture.reports_for(position)
        asked = self._asked.get(position, 0)
        self._asked[position] = asked + 1
        if not recorded:
            return None
        return recorded[min(asked, len(recorded) - 1)]

    def identify(self, wav: bytes) -> Identification | None:
        self.calls += 1
        fixture = self._fixture
        if self.calls in fixture.acr_no_match:
            return None
        truth = _truth_at(fixture.track_starts, self._clock["now"])
        if truth is None:
            return None
        start, position = truth
        track = next(t for t in fixture.release.tracks if t.position == position)
        answer = self._answer(position)
        if answer is not None and not answer.matched:
            return None
        score = (
            answer.score
            if answer is not None and answer.score is not None
            else self._UNRECORDED_SCORE
        )
        return Identification(
            title=(answer.title if answer and answer.title else track.title),
            artist=fixture.release.artist,
            album=(answer.album if answer and answer.album else fixture.release.title),
            acrid=f"sim-{position}",
            duration_ms=(
                answer.duration_ms
                if answer and answer.duration_ms is not None
                else track.duration_ms
            ),
            play_offset_ms=int((self._clock["now"] - start) * 1000),
            score=fixture.acr_scores.get(self.calls, score),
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


def drive(fixture: Fixture, make_sink, *, durations=None, segments=None):
    """Replay an example through :meth:`Orchestrator.run`, into ``make_sink``.

    Returns ``(sink, acr, machine)`` once the level trace is exhausted.
    """
    clock = {"now": 0.0}
    levels = fixture.levels
    block_s = fixture.block_ms / 1000.0
    acr = _TruthAcr(clock, fixture)
    sink = make_sink(clock)

    def _index() -> int:
        return min(int(round(clock["now"] / block_s)), len(levels) - 1)

    class _LevelSource:
        sample_rate = 44100
        channels = 2
        stalled = False
        overruns = 0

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
        Collection([fixture.release]),
        acr,
        EventDispatcher([sink]),
        durations=durations,
        segments=segments,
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


def simulate(fixture: Fixture, *, durations=None) -> dict:
    """Run one example through the pipeline; return its observable output."""
    sink, acr, machine = drive(fixture, _CapturingSink, durations=durations)
    return {
        "events": sink.events,
        "acr_calls": acr.calls,
        "final_state": machine.state.value,
    }
