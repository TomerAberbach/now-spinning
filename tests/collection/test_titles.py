"""The bounded scorer against a scoring of every pair, over random titles."""

import random
from difflib import SequenceMatcher

import pytest

from now_spinning.collection.titles import (
    Title,
    best_ratio,
    normalize,
    parsed_title,
    title_similarity,
)

_WORDS = (
    "love", "blue", "night", "train", "song", "the", "of", "in", "a", "moon",
    "so", "what", "all", "you", "me", "lover", "bluer", "nights", "i", "pt",
    "live", "remix", "mono", "edit", "version", "at", "montreux", "1959",
    "été", "’n", "&", "ac/dc", "ii", "iii",
)  # fmt: skip


def _title(rng: random.Random) -> str:
    words = [rng.choice(_WORDS) for _ in range(rng.randint(1, 5))]
    text = " ".join(words)
    shape = rng.random()
    if shape < 0.2:
        text = f"{text} ({rng.choice(_WORDS)} {rng.choice(_WORDS)})"
    elif shape < 0.3:
        text = f"{text} - {rng.choice(_WORDS)}"
    elif shape < 0.4:
        text = f"{text} / {rng.choice(_WORDS)} {rng.choice(_WORDS)}"
    elif shape < 0.45:
        text = ""
    return text.upper() if rng.random() < 0.1 else text


def _every_pair(queries: tuple[str, ...], title: Title) -> float:
    return max(
        0.0 if not q or not v else SequenceMatcher(None, q, v).ratio()
        for q in queries
        for v in title.variants()
    )


@pytest.mark.parametrize("seed", range(40))
def test_the_bounded_scorer_agrees_with_scoring_every_pair(seed: int) -> None:
    rng = random.Random(seed)
    titles = [parsed_title(_title(rng)) for _ in range(60)]
    query = Title.parse(_title(rng))
    queries = query.queries() if rng.random() < 0.7 else query.variants()
    at_least = rng.choice((0.0, 0.3, 0.6, 0.75, 0.9, 1.0))

    for title in titles:
        expected = _every_pair(queries, title)
        bounded = title_similarity(queries, title, at_least=at_least)
        if expected >= at_least:
            assert bounded == expected
        else:
            assert bounded < at_least
        assert title_similarity(queries, title) == expected


def test_a_pair_bounded_at_the_bar_is_still_scored() -> None:
    assert best_ratio(("abcd",), ("abcd",), at_least=1.0) == 1.0
    assert best_ratio(("abcd",), ("abce",), at_least=0.75) == 0.75


def test_empty_titles_score_nothing() -> None:
    assert best_ratio(("", "abc"), ("",)) == 0.0
    assert best_ratio(("",), ("abc",)) == 0.0
    assert best_ratio((), ("abc",)) == 0.0


def test_normalization_is_the_same_answer_each_time() -> None:
    assert normalize("Café ’N & Co") == normalize("Café ’N & Co") == "cafe 'n and co"
