"""Replay every recorded example; the pipeline must reproduce expected.json.

scripts/export_example.py creates examples from real session WAVs;
see examples/readme.md.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from record_keeper.catalog.release import Release, Track
from record_keeper.identify.identification import Matched, NoMatch
from record_keeper.journal import fixture
from tests.paths import EXAMPLES as _EXAMPLES_DIR
from tests.replay import _TruthIdentifier, simulate

EXAMPLES = sorted(path.parent for path in _EXAMPLES_DIR.glob("*/data.jsonl"))


@pytest.mark.parametrize(
    "example", EXAMPLES or [None], ids=[e.name for e in EXAMPLES] or ["no-examples"]
)
async def test_example_reproduces_expected_output(example: Path | None) -> None:
    if example is None:
        pytest.skip("no examples recorded yet")
    expected = json.loads((example / "expected.json").read_text())

    result = await simulate(fixture.load(example / "data.jsonl"))

    assert result == expected


async def test_recorded_answers_are_replayed_in_the_order_they_were_given() -> None:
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
        identifications=[
            (1.0, fixture.TruthIdentification(position="A1", matched=False)),
            (2.0, fixture.TruthIdentification(position="A1", score=31)),
            (
                3.0,
                fixture.TruthIdentification(
                    position="A1", album="Marbled Remixes", score=88
                ),
            ),
        ],
    )
    identifier = _TruthIdentifier({"now": 0.0}, example_fixture)

    outcomes = [await identifier.identify(b"") for _ in range(3)]

    assert isinstance(outcomes[0], NoMatch)  # nothing matched that time
    named = [o.identification for o in outcomes[1:] if isinstance(o, Matched)]
    assert [a.score for a in named] == [31, 88]
    assert named[1].album == "Marbled Remixes"
    # Asked once more than the session was, the last answer stands.
    again = await identifier.identify(b"")
    assert isinstance(again, Matched)
    assert again.identification.score == 88


async def test_a_track_the_session_never_asked_about_answers_confidently() -> None:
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

    outcome = await _TruthIdentifier({"now": 12.0}, example_fixture).identify(b"")

    assert isinstance(outcome, Matched)
    answer = outcome.identification
    assert (answer.title, answer.album) == ("Mama Bling", "Marbled")
    assert answer.score == 95
    assert answer.play_offset_ms == 12_000


BLOCK_MS = 100
QUIET_DBFS = -85.0
MUSIC_DBFS = -30.0
# What a 190 KB upload from a Pi and a fingerprint lookup cost, and squarely
# inside the 2-5 s an inter-track gap runs for.
IDENTIFY_LATENCY_S = 4.0


def _side_with_its_gap_under_the_identify() -> fixture.Fixture:
    """A side whose first inter-track gap opens as the identify goes out.

    Identification is scheduled a sample after playback is confirmed, so a
    first track that ends a sample in puts the gap and the round trip on top
    of each other — which is the one alignment where a blocking identify
    costs a gap rather than a little latency.
    """
    lead_s, first_s, gap_s, second_s, tail_s = 5.0, 14.0, 4.0, 60.0, 30.0

    def blocks(seconds: float, level: float) -> list[float]:
        return [level] * int(seconds * 1000 / BLOCK_MS)

    return fixture.Fixture(
        release=Release(
            discogs_id=1,
            title="Test Pressing",
            artist="Artist",
            tracks=(
                Track("A1", "A", 1, "One", int(first_s * 1000)),
                Track("A2", "A", 2, "Two", int(second_s * 1000)),
            ),
        ),
        block_ms=BLOCK_MS,
        levels=[
            *blocks(lead_s, QUIET_DBFS),
            *blocks(first_s, MUSIC_DBFS),
            *blocks(gap_s, QUIET_DBFS),
            *blocks(second_s, MUSIC_DBFS),
            *blocks(tail_s, QUIET_DBFS),
        ],
        track_starts=[(lead_s, "A1"), (lead_s + first_s + gap_s, "A2")],
    )


def _boundary(result: dict[str, Any]) -> list[tuple[str, str | None]]:
    """The gap and the track it led into, as the sinks were told about them."""
    return [
        (event["event"], event.get("track"))
        for event in result["events"]
        if (event["event"] == "track_ended" and not event.get("side_ended"))
        or event.get("track") == "A2"
    ]


async def test_a_gap_under_an_identify_is_still_seen() -> None:
    """A round trip must not cost the gap it happens to span.

    While an identification blocked the loop no audio was measured at all,
    so a gap that fitted inside the round trip left no trace: no silence,
    no resume, no track boundary, no webhook — the side simply appeared to
    play straight through. The identification is a task now, the blocks go
    on being measured while it is out, and the boundary lands where it
    always did.

    What the wait does still cost is the answer it was carrying. The clip
    was captured before the gap, so once the gap is held the identification
    is dropped rather than seeded into a side that has moved on (see
    ``_cancel_identify``); the first track goes unnamed and the
    arbitration after the resume names the second. One track's context
    against the whole boundary is the trade this makes deliberately.
    """
    example_fixture = _side_with_its_gap_under_the_identify()

    prompt = await simulate(example_fixture)
    slow = await simulate(example_fixture, identify_latency_s=IDENTIFY_LATENCY_S)

    assert _boundary(prompt) == [("track_ended", None), ("track_identified", "A2")]
    assert _boundary(slow) == _boundary(prompt)


async def test_scripted_identify_failures_are_survived_by_retries() -> None:
    # Same session, but the identifier misses the first two calls and scores the third
    # low-but-in-collection (the real Marbled session): the retry budget
    # and the collection-score rescue must still identify track one.
    example = _EXAMPLES_DIR / "marbled"
    if not example.exists():
        pytest.skip("marbled example not recorded")
    example_fixture = fixture.load(example / "data.jsonl")
    example_fixture.scripted_no_match = {1, 2}
    example_fixture.scripted_scores = {3: 42}

    result = await simulate(example_fixture)

    first_tracked = next(e for e in result["events"] if "track" in e)
    assert first_tracked["track"] == "A1"
    assert result["final_state"] == "idle"
