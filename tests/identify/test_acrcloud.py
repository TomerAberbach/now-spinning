from typing import Any

import pytest

from now_spinning.identify.acrcloud import (
    AcrCloudIdentifier,
    build_signature,
    parse_response,
)
from now_spinning.identify.identification import (
    ClipUnusable,
    Refused,
    Unreachable,
    Unrecognized,
)
from tests.fakes import FakeIdentifierEndpoint, identifier_against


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
                    "album": {"name": "Test Album"},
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


@pytest.mark.parametrize(
    ("offsets", "expected_play_offset_ms", "expected_clip_end_ms"),
    [
        (
            {
                "play_offset_ms": 29360,
                "db_end_time_offset_ms": 27940,
                "sample_end_time_offset_ms": 13160,
            },
            27940,
            13160,
        ),
        ({"play_offset_ms": 29360, "sample_end_time_offset_ms": 13160}, 29360, None),
        ({"play_offset_ms": 29360, "db_end_time_offset_ms": 27940}, 29360, None),
    ],
    ids=["both match ends", "no track end", "no clip end"],
)
def test_parse_response_measures_the_offset_where_the_match_ends(
    offsets: dict[str, int],
    expected_play_offset_ms: int,
    expected_clip_end_ms: int | None,
) -> None:
    payload = {
        "status": {"code": 0},
        "metadata": {"music": [{"title": "Texas Soul", **offsets}]},
    }

    (identification,) = parse_response(payload)

    assert identification.play_offset_ms == expected_play_offset_ms
    assert identification.clip_end_ms == expected_clip_end_ms


def test_parse_response_drops_fields_of_the_wrong_type() -> None:
    payload = {
        "status": {"code": 0},
        "metadata": {
            "music": [
                "not an entry",
                {
                    "title": None,
                    "artists": ["not an artist", {"name": 7}, {"name": "Test Artist"}],
                    "album": "not an album",
                    "duration_ms": "222000",
                    "play_offset_ms": 45000.5,
                    "score": True,
                    "sample_end_time_offset_ms": "9000",
                },
            ]
        },
    }

    (identification,) = parse_response(payload)

    assert identification.title == ""
    assert identification.artist == "Test Artist"
    assert identification.release_title is None
    assert identification.duration_ms is None
    assert identification.play_offset_ms is None
    assert identification.confidence is None
    assert identification.clip_end_ms is None


def test_parse_response_no_result() -> None:
    assert parse_response({"status": {"code": 1001, "msg": "No result"}}) == ()


def test_parse_response_empty_music() -> None:
    payload: dict[str, Any] = {"status": {"code": 0}, "metadata": {"music": []}}
    assert parse_response(payload) == ()


@pytest.mark.parametrize(
    "code",
    [
        0,  # recognized
        1001,  # no result
        2004,  # no fingerprint could be made of the clip
    ],
)
async def test_answers_about_the_audio_are_not_refusals(code: int) -> None:
    identifier, _ = identifier_against({"status": {"code": code, "msg": "..."}})

    assert not isinstance(await identifier.identify(b"wav"), Refused)


@pytest.mark.parametrize(
    "code",
    [
        3001,  # wrong access key
        3003,  # request count limit exceeded
        3014,  # invalid signature
        3015,  # QPS limit exceeded
    ],
)
async def test_a_code_that_turns_the_client_away_is_a_refusal(code: int) -> None:
    identifier, _ = identifier_against({"status": {"code": code, "msg": "..."}})

    assert isinstance(await identifier.identify(b"wav"), Refused)


async def test_a_status_code_that_is_a_boolean_is_not_a_refusal() -> None:
    identifier, _ = identifier_against({"status": {"code": True, "msg": "..."}})

    assert isinstance(await identifier.identify(b"wav"), Unreachable)


@pytest.mark.parametrize(
    "code",
    [
        3010,  # recognition service error
        3016,  # undocumented
    ],
)
async def test_a_service_error_or_an_undocumented_code_is_worth_trying_again(
    code: int,
) -> None:
    identifier, endpoint = identifier_against({"status": {"code": code, "msg": "?"}})

    outcomes = [await identifier.identify(b"wav") for _ in range(3)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 3


async def test_a_refused_request_stops_further_calls() -> None:
    quota_exceeded = {"status": {"code": 3003, "msg": "limit exceeded"}}
    identifier, endpoint = identifier_against(quota_exceeded)

    outcomes = [await identifier.identify(b"wav") for _ in range(5)]

    assert all(isinstance(outcome, Refused) for outcome in outcomes)
    assert endpoint.requests == 1


async def test_an_unrecognized_clip_keeps_the_client_calling() -> None:
    no_result = {"status": {"code": 1001, "msg": "No result"}}
    identifier, endpoint = identifier_against(no_result)

    outcomes = [await identifier.identify(b"wav") for _ in range(5)]

    assert all(isinstance(outcome, Unrecognized) for outcome in outcomes)
    assert endpoint.requests == 5


async def test_a_clip_the_service_cannot_use_is_not_unrecognized() -> None:
    identifier, endpoint = identifier_against({"status": {"code": 2004, "msg": "bad"}})

    outcomes = [await identifier.identify(b"wav") for _ in range(2)]

    assert all(isinstance(outcome, ClipUnusable) for outcome in outcomes)
    assert endpoint.requests == 2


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


def _identifier_over(status: int) -> tuple[AcrCloudIdentifier, FakeIdentifierEndpoint]:
    return identifier_against({}, status=status)


async def test_a_response_with_no_status_code_is_not_a_refusal() -> None:
    identifier, endpoint = identifier_against({"status": {"msg": "???"}})

    outcomes = [await identifier.identify(b"wav") for _ in range(3)]

    assert all(isinstance(outcome, Unreachable) for outcome in outcomes)
    assert endpoint.requests == 3


@pytest.mark.parametrize("body", [None, [], "ok", 3, {"status": "error"}])
async def test_a_body_that_is_not_a_status_is_unreachable(body: object) -> None:
    identifier, _ = identifier_against(body)

    assert isinstance(await identifier.identify(b"wav"), Unreachable)


async def test_a_refusal_waits_as_long_as_its_retry_after_asks() -> None:
    identifier, _ = identifier_against({}, status=429, headers={"Retry-After": "30"})

    assert await identifier.identify(b"wav") == Refused(retry_after_s=30.0)


async def test_a_limit_on_calls_a_second_cools_off_sooner_than_a_quota() -> None:
    over_quota, _ = identifier_against({"status": {"code": 3003, "msg": "..."}})
    over_qps, _ = identifier_against({"status": {"code": 3015, "msg": "..."}})

    quota_outcome = await over_quota.identify(b"wav")
    qps_outcome = await over_qps.identify(b"wav")

    assert isinstance(quota_outcome, Refused)
    assert isinstance(qps_outcome, Refused)
    assert qps_outcome.retry_after_s < quota_outcome.retry_after_s


async def test_a_refusal_reports_how_long_identification_cools_off() -> None:
    identifier, _ = identifier_against(
        {"status": {"code": 3003, "msg": "limit exceeded"}}
    )

    outcome = await identifier.identify(b"wav")

    assert isinstance(outcome, Refused)
    assert outcome.retry_after_s > 0
