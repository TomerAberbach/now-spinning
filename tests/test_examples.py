import json
from pathlib import Path
from typing import Any

import pytest

from now_spinning.collection.release import Release, Track
from now_spinning.example import Example, TrackStart, TruthIdentification
from now_spinning.example import load as load_example
from now_spinning.example.replay import Clock, Scripted, TruthIdentifier, simulate
from now_spinning.identify.identification import Recognized, Unrecognized
from tests.paths import EXAMPLES as _EXAMPLES_DIR

EXAMPLES = sorted(path.parent for path in _EXAMPLES_DIR.glob("*/data.jsonl"))


@pytest.mark.parametrize(
    "example", EXAMPLES or [None], ids=[e.name for e in EXAMPLES] or ["no-examples"]
)
async def test_example_reproduces_expected_output(example: Path | None) -> None:
    if example is None:
        pytest.skip("no examples recorded yet")
    expected = json.loads((example / "expected.json").read_text())

    result = await simulate(load_example(example / "data.jsonl"))

    assert result == expected


async def test_recorded_answers_are_replayed_in_the_order_they_were_given() -> None:
    loaded = Example(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(Track("A1", "Mama Bling", 221_000),),
        ),
        block_ms=100,
        levels=[-50.0],
        track_starts=[TrackStart(0.0, "A1")],
        identifications=[
            (1.0, TruthIdentification(position="A1", matched=False)),
            (2.0, TruthIdentification(position="A1", confidence=31)),
            (
                3.0,
                TruthIdentification(
                    position="A1", album="Marbled Remixes", confidence=88
                ),
            ),
        ],
    )
    identifier = TruthIdentifier(Clock(), loaded)

    outcomes = [await identifier.identify(b"") for _ in range(3)]

    assert isinstance(outcomes[0], Unrecognized)
    named = [o.best for o in outcomes[1:] if isinstance(o, Recognized)]
    assert [a.confidence for a in named] == [31, 88]
    assert named[1].album == "Marbled Remixes"
    again = await identifier.identify(b"")
    assert isinstance(again, Recognized)
    assert again.best.confidence == 88


async def test_a_track_the_session_never_asked_about_answers_confidently() -> None:
    loaded = Example(
        release=Release(
            discogs_id=1,
            title="Marbled",
            artist="Abhi the Nomad",
            tracks=(Track("A1", "Mama Bling", 221_000),),
        ),
        block_ms=100,
        levels=[-50.0],
        track_starts=[TrackStart(0.0, "A1")],
    )

    outcome = await TruthIdentifier(Clock(now=12.0), loaded).identify(b"")

    assert isinstance(outcome, Recognized)
    answer = outcome.best
    assert (answer.title, answer.album) == ("Mama Bling", "Marbled")
    assert answer.confidence == 95
    assert answer.play_offset_ms == 12_000


BLOCK_MS = 100
QUIET_DBFS = -85.0
MUSIC_DBFS = -30.0
IDENTIFY_LATENCY_S = 4.0  # a Pi's upload and the lookup, as long as a gap runs


def _side_with_its_gap_under_the_identify() -> Example:
    # The first track ends about a clip after playback confirms, so the gap
    # opens while the identify is out.
    lead_s, first_s, gap_s, second_s, tail_s = 5.0, 14.0, 4.0, 60.0, 30.0

    def blocks(seconds: float, level: float) -> list[float]:
        return [level] * int(seconds * 1000 / BLOCK_MS)

    return Example(
        release=Release(
            discogs_id=1,
            title="Test Pressing",
            artist="Artist",
            tracks=(
                Track("A1", "One", int(first_s * 1000)),
                Track("A2", "Two", int(second_s * 1000)),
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
        track_starts=[
            TrackStart(lead_s, "A1"),
            TrackStart(lead_s + first_s + gap_s, "A2"),
        ],
    )


def _boundary(result: dict[str, Any]) -> list[tuple[str, str | None]]:
    return [
        (event["event"], event.get("track"))
        for event in result["events"]
        if (event["event"] == "track_ended" and not event.get("side_ended"))
        or event.get("track") == "A2"
    ]


async def test_a_gap_under_an_identify_is_still_seen() -> None:
    loaded = _side_with_its_gap_under_the_identify()

    prompt = await simulate(loaded)
    slow = await simulate(loaded, identify_latency_s=IDENTIFY_LATENCY_S)

    assert _boundary(prompt) == [("track_ended", None), ("track_identified", "A2")]
    assert _boundary(slow) == _boundary(prompt)


async def test_scripted_identify_failures_are_survived_by_retries() -> None:
    example = _EXAMPLES_DIR / "marbled"
    if not example.exists():
        pytest.skip("marbled example not recorded")
    loaded = load_example(example / "data.jsonl")

    result = await simulate(
        loaded, scripted=Scripted(no_match={1, 2}, confidences={3: 42})
    )

    first_tracked = next(e for e in result["events"] if "track" in e)
    assert first_tracked["track"] == "A1"
    assert result["final_state"] == "idle"
