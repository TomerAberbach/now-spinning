"""The bounded scorer against a scoring of every pair, over random titles."""

import random
from difflib import SequenceMatcher

import pytest

from now_spinning.collection.titles import (
    Title,
    TitleForm,
    TitleSearch,
    best_ratio,
    normalize,
    parsed_title,
)


@pytest.mark.parametrize("seed", range(40))
def test_the_bounded_scorer_agrees_with_scoring_every_pair(seed: int) -> None:
    rng = random.Random(seed)
    titles = [parsed_title(_title(rng)) for _ in range(60)]
    searches = Title.parse(_title(rng)).searches()
    at_least = rng.choice((0.0, 0.3, 0.6, 0.75, 0.9, 1.0))

    for search in searches:
        for title in titles:
            expected = _every_pair(search, title)
            bounded = search.similarity(title, at_least=at_least)
            if expected >= at_least:
                assert bounded == expected
            else:
                assert bounded < at_least
            assert search.similarity(title) == expected


def _title(rng: random.Random) -> str:
    words = [rng.choice(_WORDS) for _ in range(rng.randint(1, 5))]
    text = " ".join(words)
    shape = rng.random()
    if shape < 0.2:
        text = f"{text} ({rng.choice(_WORDS)} {rng.choice(_WORDS)})"
    elif shape < 0.3:
        text = f"{text} - {rng.choice(_WORDS)}"
    elif shape < 0.35:
        text = f"{text} - {' '.join(rng.choice(_WORDS) for _ in range(3))}"
    elif shape < 0.4:
        text = f"{text} / {rng.choice(_WORDS)} {rng.choice(_WORDS)}"
    elif shape < 0.45:
        text = ""
    return text.upper() if rng.random() < 0.1 else text


_WORDS = (
    "love", "blue", "night", "train", "song", "the", "of", "in", "a", "moon",
    "so", "what", "all", "you", "me", "lover", "bluer", "nights", "i", "pt",
    "live", "remix", "mono", "edit", "version", "at", "montreux", "1959",
    "été", "’n", "&", "ac/dc", "ii", "iii",
)  # fmt: skip


def _every_pair(search: TitleSearch, title: Title) -> float:
    candidates = (
        (title.unqualified_text,)
        if search.form is TitleForm.QUALIFIER
        else title.variants()
    )
    return max(
        0.0 if not q or not v else SequenceMatcher(None, q, v).ratio()
        for q in search.queries
        for v in candidates
    )


def test_a_title_is_searched_as_given_then_unqualified_then_by_its_qualifier() -> None:
    forms = [
        s.form for s in Title.parse("Overture - The Phantom Of The Opera").searches()
    ]

    assert forms == [TitleForm.AS_GIVEN, TitleForm.UNQUALIFIED, TitleForm.QUALIFIER]
    assert [s.form for s in Title.parse("Money").searches()] == [TitleForm.AS_GIVEN]


def test_a_pair_bounded_at_the_bar_is_still_scored() -> None:
    assert best_ratio(("abcd",), ("abcd",), at_least=1.0) == 1.0
    assert best_ratio(("abcd",), ("abce",), at_least=0.75) == 0.75


def test_empty_titles_score_nothing() -> None:
    assert best_ratio(("", "abc"), ("",)) == 0.0
    assert best_ratio(("",), ("abc",)) == 0.0
    assert best_ratio((), ("abc",)) == 0.0


def test_normalization_is_the_same_answer_each_time() -> None:
    assert normalize("Café ’N & Co") == normalize("Café ’N & Co") == "cafe 'n and co"


@pytest.mark.parametrize(
    ("query", "listed", "expected"),
    [
        ("City Of Stars / May Finally Come True", "City Of Stars", 0),
        ("City Of Stars / May Finally Come True", "May Finally Come True", 1),
        ("Epilogue", "Epilogue / The End", 0),
        ("The End", "Epilogue / The End", 1),
        ("City Of Stars", "City Of Stars", None),
        ("Epilogue / The End", "Epilogue / The End", None),
        ("City Of Stars (Humming)", "City Of Stars", None),
        (
            "City Of Stars / May Finally Come True (From La La Land)",
            "City Of Stars / May Finally Come True",
            None,
        ),
        ("Epilogue / The End", "Epilogue / The End (Live)", None),
        ("Epilogue / The End / Credits", "Epilogue / The End", 0),
        (
            "One Summer's Day (Japanese Version / from 'Spirited Away')",
            "Spirited Away",
            None,
        ),
    ],
)
def test_a_medley_scored_against_one_of_its_parts_is_flagged(
    query: str, listed: str, expected: int | None
) -> None:
    search, listed_title = Title.parse(query).searches()[0], Title.parse(listed)
    similarity = search.similarity(listed_title)

    assert search.medley_part(listed_title, similarity) is expected
