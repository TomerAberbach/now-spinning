from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest

from now_spinning.config import IdentifyConfig
from now_spinning.identify.acrcloud import (
    AcrCloudIdentifier,
    build_signature,
    parse_response,
    refused,
)
from now_spinning.identify.identification import (
    ClipUnusable,
    Refused,
    Unreachable,
    Unrecognized,
)
from tests.fakes import acr_client_against


def test_signature_matches_precomputed_hmac() -> None:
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
                    "album": {"name": "Test AlbumSession"},
                    "acrid": "abc123",
                    "duration_ms": 222000,
                    "play_offset_ms": 45000,
                    "score": 93,
                }
            ]
        },
    }
    identifications = parse_response(payload)
    assert len(identifications) == 1
    identification = identifications[0]
    assert identification.title == "Test Track"
    assert identification.artist == "Test Artist"
    assert identification.fingerprint_id == "abc123"
    assert identification.play_offset_ms == 45000
    assert identification.confidence == 93


def test_parse_response_no_result() -> None:
    assert parse_response({"status": {"code": 1001, "msg": "No result"}}) == ()


def test_parse_response_empty_music() -> None:
    payload: dict[str, Any] = {"status": {"code": 0}, "metadata": {"music": []}}
    assert parse_response(payload) == ()


@pytest.mark.parametrize(
    "code",
    [
        0,  # matched
        1001,  # no result
        2004,  # no fingerprint could be made of the clip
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


async def test_a_refused_request_stops_further_calls() -> None:
    quota_exceeded = {"status": {"code": 3003, "msg": "limit exceeded"}}
    identifier, endpoint = acr_client_against(quota_exceeded)

    outcomes = [await identifier.identify(b"wav") for _ in range(5)]

    assert all(isinstance(outcome, Refused) for outcome in outcomes)
    assert endpoint.requests == 1


async def test_a_no_match_keeps_the_client_calling() -> None:
    no_result = {"status": {"code": 1001, "msg": "No result"}}
    identifier, endpoint = acr_client_against(no_result)

    outcomes = [await identifier.identify(b"wav") for _ in range(5)]

    assert all(isinstance(outcome, Unrecognized) for outcome in outcomes)
    assert endpoint.requests == 5


async def test_a_clip_the_service_cannot_use_is_not_a_no_match() -> None:
    identifier, endpoint = acr_client_against({"status": {"code": 2004, "msg": "bad"}})

    outcomes = [await identifier.identify(b"wav") for _ in range(2)]

    assert all(isinstance(outcome, ClipUnusable) for outcome in outcomes)
    assert endpoint.requests == 2


class _FailingAcrEndpoint:
    def __init__(self, status: int):
        self._status = status
        self.requests = 0

    async def post(
        self, url: str, data: dict[str, str], files: dict[str, Any]
    ) -> SimpleNamespace:
        self.requests += 1
        response = SimpleNamespace(status_code=self._status)

        def raise_for_status() -> None:
            raise httpx2.HTTPStatusError(
                f"HTTP {self._status}",
                request=cast("httpx2.Request", None),
                response=cast("httpx2.Response", response),
            )

        response.raise_for_status = raise_for_status
        return response


def _identifier_over(status: int) -> tuple[AcrCloudIdentifier, _FailingAcrEndpoint]:
    endpoint = _FailingAcrEndpoint(status)
    return AcrCloudIdentifier(
        IdentifyConfig(), "key", "secret", client=cast("httpx2.AsyncClient", endpoint)
    ), endpoint


@pytest.mark.parametrize("status", [401, 403, 429])
async def test_a_status_that_turns_us_away_stops_the_calls(status: int) -> None:
    identifier, endpoint = _identifier_over(status)

    outcomes = [await identifier.identify(b"wav") for _ in range(4)]

    assert all(isinstance(outcome, Refused) for outcome in outcomes)
    assert endpoint.requests == 1


@pytest.mark.parametrize("status", [500, 503])
async def test_a_server_error_is_worth_trying_again_sooner(status: int) -> None:
    identifier, endpoint = _identifier_over(status)

    outcomes = [await identifier.identify(b"wav") for _ in range(4)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 4


async def test_a_response_with_no_status_code_is_not_a_refusal() -> None:
    identifier, endpoint = acr_client_against({"status": {"msg": "???"}})

    outcomes = [await identifier.identify(b"wav") for _ in range(3)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 3


async def test_a_refusal_reports_how_long_identification_is_paused() -> None:
    identifier, _ = acr_client_against(
        {"status": {"code": 3003, "msg": "limit exceeded"}}
    )

    outcome = await identifier.identify(b"wav")

    assert isinstance(outcome, Refused)
    assert outcome.retry_after_s > 0
    assert (outcome.code, outcome.detail) == (3003, "limit exceeded")
