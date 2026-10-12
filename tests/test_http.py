from datetime import UTC, datetime

import httpx2
import pytest

from now_spinning.http import MAX_RETRY_AFTER_S, retry_after_s

_NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("header", "expected_s"),
    [
        ("30", 30.0),
        ("1.5", 1.5),
        ("0", 0.0),
        ("Sat, 10 Oct 2026 12:02:00 GMT", 120.0),
        ("Sat, 10 Oct 2026 11:00:00 GMT", 0.0),
    ],
)
def test_retry_after_is_seconds_or_a_date(header: str, expected_s: float) -> None:
    response = httpx2.Response(429, headers={"Retry-After": header})

    assert retry_after_s(response, _NOW) == expected_s


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Retry-After": "soon"},
        {"Retry-After": "-5"},
        {"Retry-After": "nan"},
    ],
)
def test_retry_after_is_none_where_it_asks_for_no_wait(
    headers: dict[str, str],
) -> None:
    assert retry_after_s(httpx2.Response(429, headers=headers), _NOW) is None


@pytest.mark.parametrize("header", ["inf", "1e12", "Fri, 31 Dec 9999 23:59:59 GMT"])
def test_retry_after_waits_at_most_a_day(header: str) -> None:
    response = httpx2.Response(429, headers={"Retry-After": header})

    assert retry_after_s(response, _NOW) == MAX_RETRY_AFTER_S
