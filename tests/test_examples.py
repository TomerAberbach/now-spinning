"""Replay every recorded example; the pipeline must reproduce expected.json.

scripts/export_example.py creates examples from real session WAVs;
see examples/readme.md.
"""

import json
from pathlib import Path

import pytest
from album_sim import simulate

EXAMPLES = sorted(
    path.parent for path in Path(__file__).parent.parent.glob("examples/*/data.json")
)


@pytest.mark.parametrize(
    "example", EXAMPLES or [None], ids=[e.name for e in EXAMPLES] or ["no-examples"]
)
def test_example_reproduces_expected_output(example):
    if example is None:
        pytest.skip("no examples recorded yet")
    data = json.loads((example / "data.json").read_text())
    expected = json.loads((example / "expected.json").read_text())

    result = simulate(data)

    assert result == expected


def test_scripted_acr_failures_are_survived_by_retries():
    # Same session, but ACR misses the first two calls and scores the third
    # low-but-in-collection (the real Marbled session): the retry budget
    # and the collection-score rescue must still identify track one.
    example = Path(__file__).parent.parent / "examples" / "marbled"
    if not example.exists():
        pytest.skip("marbled example not recorded")
    data = json.loads((example / "data.json").read_text())
    data["acr_no_match"] = [1, 2]
    data["acr_scores"] = {"3": 42}

    result = simulate(data)

    first_tracked = next(e for e in result["events"] if "track" in e)
    assert first_tracked["track"] == "A1"
    assert result["final_state"] == "idle"
