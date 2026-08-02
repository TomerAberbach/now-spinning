from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest

import record_keeper.identify.acrcloud as acrcloud
from record_keeper.config import IdentifyConfig
from record_keeper.identify.acrcloud import (
    AcrClient,
    build_signature,
    parse_response,
    refused,
)
from record_keeper.identify.identification import (
    ClipUnusable,
    NoMatch,
    Refused,
    Unreachable,
)
from tests.fakes import acr_client_against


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
    assert ident.fingerprint_id == "abc123"
    assert ident.play_offset_ms == 45000
    assert ident.confidence == 93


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


async def test_a_refused_request_stops_further_calls() -> None:
    quota_exceeded = {"status": {"code": 3003, "msg": "limit exceeded"}}
    client, endpoint = acr_client_against(quota_exceeded)

    outcomes = [await client.identify(b"wav") for _ in range(5)]

    # Every one says it was refused, including the four that never left the
    # process: a call not made is not a clip that matched nothing.
    assert all(isinstance(outcome, Refused) for outcome in outcomes)
    assert endpoint.requests == 1


async def test_a_no_match_keeps_the_client_calling() -> None:
    no_result = {"status": {"code": 1001, "msg": "No result"}}
    client, endpoint = acr_client_against(no_result)

    outcomes = [await client.identify(b"wav") for _ in range(5)]

    assert all(isinstance(outcome, NoMatch) for outcome in outcomes)
    assert endpoint.requests == 5


async def test_a_clip_the_service_cannot_use_is_not_a_no_match() -> None:
    # Ours to fix by sampling again, unlike a no-match and unlike a refusal.
    client, endpoint = acr_client_against({"status": {"code": 2004, "msg": "bad"}})

    outcomes = [await client.identify(b"wav") for _ in range(2)]

    assert all(isinstance(outcome, ClipUnusable) for outcome in outcomes)
    assert endpoint.requests == 2


class _FailingAcrEndpoint:
    """An endpoint answering at the protocol level rather than in a body."""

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


def _client_over(status: int) -> tuple[AcrClient, _FailingAcrEndpoint]:
    endpoint = _FailingAcrEndpoint(status)
    return AcrClient(
        IdentifyConfig(), "key", "secret", client=cast("httpx2.AsyncClient", endpoint)
    ), endpoint


@pytest.mark.parametrize("status", [401, 403, 429])
async def test_a_status_that_turns_us_away_stops_the_calls(status: int) -> None:
    # A rotated key or a spent quota answered at the protocol level is the
    # same refusal as one in the body, and used to cost a request per attempt.
    client, endpoint = _client_over(status)

    outcomes = [await client.identify(b"wav") for _ in range(4)]

    assert all(isinstance(outcome, Refused) for outcome in outcomes)
    assert endpoint.requests == 1


@pytest.mark.parametrize("status", [500, 503])
async def test_a_server_error_is_worth_trying_again_sooner(status: int) -> None:
    client, endpoint = _client_over(status)

    outcomes = [await client.identify(b"wav") for _ in range(4)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 4


async def test_a_response_with_no_status_code_is_not_a_refusal() -> None:
    # A garbled body is a response we cannot read, not a service turning us
    # away, and treating it as one stopped identification for ten minutes.
    client, endpoint = acr_client_against({"status": {"msg": "???"}})

    outcomes = [await client.identify(b"wav") for _ in range(3)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 3


async def test_a_refusal_reports_how_long_identification_is_paused() -> None:
    client, _ = acr_client_against({"status": {"code": 3003, "msg": "limit exceeded"}})

    outcome = await client.identify(b"wav")

    # The caller rations identify attempts and needs to know how long a call
    # would reach nothing for.
    assert isinstance(outcome, Refused)
    assert 0 < outcome.retry_after_s <= acrcloud._COOL_OFF_S
    assert (outcome.code, outcome.detail) == (3003, "limit exceeded")
