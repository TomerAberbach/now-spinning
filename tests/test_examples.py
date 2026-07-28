"""Replay every recorded example; the pipeline must reproduce expected.json.

scripts/export_example.py creates examples from real session WAVs;
see examples/readme.md.
"""

import json

import pytest

from record_keeper.journal import fixture
from record_keeper.models import Release, Track
from tests.paths import EXAMPLES as _EXAMPLES_DIR
from tests.replay import _TruthAcr, simulate

EXAMPLES = sorted(path.parent for path in _EXAMPLES_DIR.glob("*/data.jsonl"))


@pytest.mark.parametrize(
    "example", EXAMPLES or [None], ids=[e.name for e in EXAMPLES] or ["no-examples"]
)
def test_example_reproduces_expected_output(example):
    if example is None:
        pytest.skip("no examples recorded yet")
    expected = json.loads((example / "expected.json").read_text())

    result = simulate(fixture.load(example / "data.jsonl"))

    assert result == expected


def test_recorded_acr_answers_are_replayed_in_the_order_they_were_given():
    example_fixture = fixture.Fixture(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(Track("A1", "A", 1, "Mama Bling", 221_000),),
        ),
        block_ms=100,
        levels=[-50.0],
        track_starts=[(0.0, "A1")],
        acr_reports=[
            (1.0, fixture.TruthAcr(position="A1", matched=False)),
            (2.0, fixture.TruthAcr(position="A1", score=31)),
            (3.0, fixture.TruthAcr(position="A1", album="Marbled Remixes", score=88)),
        ],
    )
    acr = _TruthAcr({"now": 0.0}, example_fixture)

    answers = [acr.identify(b""), acr.identify(b""), acr.identify(b"")]

    assert answers[0] is None  # ACR matched nothing that time
    assert [a.score for a in answers[1:]] == [31, 88]
    assert answers[2].album == "Marbled Remixes"
    # Asked once more than the session was, the last answer stands.
    assert acr.identify(b"").score == 88


def test_a_track_the_session_never_asked_about_answers_confidently():
    example_fixture = fixture.Fixture(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(Track("A1", "A", 1, "Mama Bling", 221_000),),
        ),
        block_ms=100,
        levels=[-50.0],
        track_starts=[(0.0, "A1")],
    )

    answer = _TruthAcr({"now": 12.0}, example_fixture).identify(b"")

    assert (answer.title, answer.album) == ("Mama Bling", "Marbled")
    assert answer.score == 95
    assert answer.play_offset_ms == 12_000


def test_scripted_acr_failures_are_survived_by_retries():
    # Same session, but ACR misses the first two calls and scores the third
    # low-but-in-collection (the real Marbled session): the retry budget
    # and the collection-score rescue must still identify track one.
    example = _EXAMPLES_DIR / "marbled"
    if not example.exists():
        pytest.skip("marbled example not recorded")
    example_fixture = fixture.load(example / "data.jsonl")
    example_fixture.acr_no_match = {1, 2}
    example_fixture.acr_scores = {3: 42}

    result = simulate(example_fixture)

    first_tracked = next(e for e in result["events"] if "track" in e)
    assert first_tracked["track"] == "A1"
    assert result["final_state"] == "idle"
