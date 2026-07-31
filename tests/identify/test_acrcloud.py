from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest

import record_keeper.identify.acrcloud as acrcloud
from record_keeper.config import AcrConfig
from record_keeper.identify.acrcloud import (
    AcrClient,
    build_signature,
    parse_response,
    refused,
)


def test_signature_matches_precomputed_hmac() -> None:
    # Independently computed: base64(HMAC-SHA1("POST\n/v1/identify\ntest_key\n
    # audio\n1\n1700000000", "test_secret")).
    expected = "J+NymOC5ws+MG/Y3eey+bTchzOo="
    assert build_signature("test_key", "test_secret", "1700000000") == expected


def test_signature_is_stable_for_fixed_inputs() -> None:
    a = build_signature("k", "s", "1234567890")
    b = build_signature("k", "s", "1234567890")
    assert a == b


def test_parse_response_success() -> None:
    payload = {
        "status": {"code": 0, "msg": "Success"},
        "metadata": {
            "music": [
                {
                    "title": "Test Track",
                    "artists": [{"name": "Test Artist"}],
                    "album": {"name": "Test Album"},
                    "acrid": "abc123",
                    "duration_ms": 222000,
                    "play_offset_ms": 45000,
                    "score": 93,
                }
            ]
        },
    }
    ident = parse_response(payload)
    assert ident is not None
    assert ident.title == "Test Track"
    assert ident.artist == "Test Artist"
    assert ident.acrid == "abc123"
    assert ident.play_offset_ms == 45000
    assert ident.score == 93


def test_parse_response_no_result() -> None:
    assert parse_response({"status": {"code": 1001, "msg": "No result"}}) is None


def test_parse_response_empty_music() -> None:
    payload: dict[str, Any] = {"status": {"code": 0}, "metadata": {"music": []}}
    assert parse_response(payload) is None


@pytest.mark.parametrize(
    "code",
    [
        0,  # success
        1001,  # no result: the audio just didn't match
        2004,  # unable to generate a fingerprint from this clip
    ],
)
def test_answers_about_the_audio_are_not_refusals(code: int) -> None:
    assert refused({"status": {"code": code, "msg": "..."}}) is None


@pytest.mark.parametrize(
    "code",
    [
        3001,  # invalid access key
        3003,  # limit exceeded
        3000,  # internal server error
    ],
)
def test_service_level_rejections_are_refusals(code: int) -> None:
    assert refused({"status": {"code": code, "msg": "..."}}) == (code, "...")


class FakeAcrEndpoint:
    """Stands in for the ACR HTTP endpoint; counts the requests it serves."""

    def __init__(self, payload: dict[str, Any]):
        self._payload = payload
        self.requests = 0

    async def post(
        self,
        url: str,
        data: dict[str, str],
        files: dict[str, Any],
        timeout: Any,
    ) -> SimpleNamespace:
        self.requests += 1
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: self._payload
        )


def client_against(payload: dict[str, Any]) -> tuple[AcrClient, FakeAcrEndpoint]:
    endpoint = FakeAcrEndpoint(payload)
    client = AcrClient(
        AcrConfig(), "key", "secret", session=cast("httpx2.AsyncClient", endpoint)
    )
    return client, endpoint


async def test_a_refused_request_stops_further_calls() -> None:
    quota_exceeded = {"status": {"code": 3003, "msg": "limit exceeded"}}
    client, endpoint = client_against(quota_exceeded)

    results = [await client.identify(b"wav") for _ in range(5)]

    assert results == [None] * 5
    assert endpoint.requests == 1


async def test_a_no_match_keeps_the_client_calling() -> None:
    no_result = {"status": {"code": 1001, "msg": "No result"}}
    client, endpoint = client_against(no_result)

    results = [await client.identify(b"wav") for _ in range(5)]

    assert results == [None] * 5
    assert endpoint.requests == 5


async def test_a_refusal_reports_how_long_identification_is_paused() -> None:
    client, _ = client_against({"status": {"code": 3003, "msg": "limit exceeded"}})
    assert client.cool_off_remaining_s == 0

    await client.identify(b"wav")

    # The caller rations identify attempts and needs to know an attempt spent
    # here would reach nothing.
    assert 0 < client.cool_off_remaining_s <= acrcloud._COOL_OFF_S
