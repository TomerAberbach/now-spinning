from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import math
import time
from typing import Any

import httpx2

from .. import journal
from ..clock import utc_now
from ..config import IdentifyConfig, WrongSecret
from ..files import as_array, as_object, integer, number, text
from ..http import open_client, retry_after_s
from ..journal import entries
from .identification import (
    ClipUnusable,
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Refused,
    Unreachable,
    Unrecognized,
)


class AcrCloudIdentifier(Identifier):
    def __init__(
        self,
        config: IdentifyConfig,
        access_key: str,
        access_secret: str,
        *,
        host: str | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        if not access_key or not access_secret:
            raise WrongSecret(
                "set ACRCLOUD_ACCESS_KEY and ACRCLOUD_ACCESS_SECRET in .env"
            )
        self._access_key = access_key
        self._access_secret = access_secret
        self._url = f"https://{host or DEFAULT_HOST}{_ENDPOINT}"
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)
        self._timeout_s = config.timeout_s
        self._refused_until = -math.inf

    async def aclose(self) -> None:
        await self._client.aclose()

    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome:
        cooling_off = self._cooling_off()
        if cooling_off is not None:
            return cooling_off
        form_fields = self._form_fields(wav_bytes)
        started = time.monotonic()
        try:
            body = await self._post(form_fields, wav_bytes)
        except httpx2.HTTPStatusError as error:
            return self._http_error_outcome(started, error)
        except (httpx2.HTTPError, ValueError, TimeoutError) as error:
            self._journal_outcome(
                started, recognized=False, payload={"error": repr(error)}
            )
            return Unreachable()
        return self._reply_outcome(started, body)

    def _cooling_off(self) -> Refused | None:
        remaining = self._refused_until - time.monotonic()
        return Refused(retry_after_s=remaining) if remaining > 0 else None

    def _form_fields(self, wav_bytes: bytes) -> dict[str, str]:
        timestamp = str(int(utc_now().timestamp()))
        return {
            "access_key": self._access_key,
            "sample_bytes": str(len(wav_bytes)),
            "timestamp": timestamp,
            "signature": build_signature(
                self._access_key, self._access_secret, timestamp
            ),
            "data_type": _DATA_TYPE,
            "signature_version": _SIGNATURE_VERSION,
        }

    async def _post(self, form_fields: dict[str, str], wav_bytes: bytes) -> Any:
        files = {"sample": ("sample.wav", wav_bytes, "audio/wav")}
        # Bounds the whole exchange: httpx times each phase separately, so a
        # request that keeps barely making progress outlives ``timeout_s``
        # several times over.
        async with asyncio.timeout(self._timeout_s):
            response = await self._client.post(self._url, data=form_fields, files=files)
            response.raise_for_status()
            return response.json()

    def _http_error_outcome(
        self, started: float, error: httpx2.HTTPStatusError
    ) -> IdentifyOutcome:
        response = error.response
        self._journal_outcome(
            started,
            recognized=False,
            payload={
                "error": repr(error),
                "body": response.text,
                "retry_after": response.headers.get("Retry-After"),
            },
        )
        status = response.status_code
        if status not in _REFUSING_STATUSES:
            return Unreachable()
        wait_s = retry_after_s(response, utc_now())
        return self._begin_cool_off(
            status, f"HTTP {status}", _COOL_OFF_S if wait_s is None else wait_s
        )

    def _reply_outcome(self, started: float, body: Any) -> IdentifyOutcome:
        payload = as_object(body) if isinstance(body, dict) else {"body": body}
        code = status_code(payload)
        if code in _REFUSING_CODES:
            self._journal_outcome(started, recognized=False, payload=payload)
            detail = str(as_object(payload.get("status")).get("msg", ""))
            return self._begin_cool_off(
                code, detail, _QPS_COOL_OFF_S if code == _QPS_EXCEEDED else _COOL_OFF_S
            )
        identifications = parse_response(payload)
        self._journal_outcome(
            started, recognized=bool(identifications), payload=payload
        )
        return outcome(code, identifications)

    @staticmethod
    def _journal_outcome(
        started: float, *, recognized: bool, payload: dict[str, Any]
    ) -> None:
        journal.write(
            entries.IdentifyReturned(
                recognized=recognized,
                latency_ms=int((time.monotonic() - started) * 1000),
                raw=payload,
            )
        )

    def _begin_cool_off(self, code: int, message: str, cool_off_s: float) -> Refused:
        journal.write(
            entries.IdentifyRefused(code=code, detail=message, cool_off_s=cool_off_s)
        )
        self._refused_until = time.monotonic() + cool_off_s
        return Refused(retry_after_s=cool_off_s)


DEFAULT_HOST = "identify-us-west-2.acrcloud.com"
"""A project in another region answers only on its own host."""


def build_signature(access_key: str, access_secret: str, timestamp: str) -> str:
    string_to_sign = "\n".join(
        ["POST", _ENDPOINT, access_key, _DATA_TYPE, _SIGNATURE_VERSION, timestamp]
    )
    digest = hmac.new(
        access_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


_ENDPOINT = "/v1/identify"
_DATA_TYPE = "audio"
_SIGNATURE_VERSION = "1"

_REFUSING_STATUSES = frozenset({401, 403, 429})
"""HTTP refusals meaning the same as an in-body one. A 5xx is worth retrying sooner."""


def outcome(
    code: int | None, identifications: tuple[Identification, ...]
) -> IdentifyOutcome:
    """What a reply that refused nothing comes to, from its status code."""
    if identifications:
        return Recognized(identifications=identifications)
    if code in (_SUCCESS, _NO_RESULT):
        return Unrecognized()
    if code in _CLIP_UNUSABLE:
        return ClipUnusable()
    # A service error, an undocumented code, or no readable code. A refusal
    # would stop identification for the whole cool-off over one bad reply.
    return Unreachable()


# The status codes, from https://docs.acrcloud.com/sdk-reference/error-codes.
# An undocumented code is treated as unreachable.
_SUCCESS = 0
_NO_RESULT = 1001
_CLIP_UNUSABLE = frozenset({2004})
"""The code for a clip the service could not fingerprint. A fresh clip may do better,
so it starts no cool-off."""
_QPS_EXCEEDED = 3015
_REFUSING_CODES = frozenset({3001, 3002, 3003, 3006, 3014, _QPS_EXCEEDED})
"""A wrong key, a malformed request, an exhausted quota, invalid arguments, an invalid
signature and the QPS limit. Every call in the cool-off would fail the same way."""


def parse_response(payload: dict[str, Any]) -> tuple[Identification, ...]:
    if status_code(payload) != _SUCCESS:
        return ()
    music_list = as_array(as_object(payload.get("metadata")).get("music"))
    return tuple(
        _identification(music) for music in map(as_object, music_list) if music
    )


def _identification(music: dict[str, Any]) -> Identification:
    names = (
        text(as_object(artist_payload).get("name"))
        for artist_payload in as_array(music.get("artists"))
    )
    play_offset_ms, clip_end_ms = _matched_end(music)
    return Identification(
        title=(text(music.get("title")) or "").strip(),
        artist=", ".join(filter(None, names)).strip(),
        release_title=text(as_object(music.get("album")).get("name")),
        fingerprint_id=text(music.get("acrid")),
        duration_ms=integer(music.get("duration_ms")),
        play_offset_ms=play_offset_ms,
        confidence=number(music.get("score")),
        clip_end_ms=clip_end_ms,
    )


def _matched_end(music: dict[str, Any]) -> tuple[int | None, int | None]:
    """Where the match ends in the track, and in the clip.

    The `*_time_offset_ms` fields place the match in both, see
    https://docs.acrcloud.com/metadata/music. ``play_offset_ms`` is the track's
    position near the clip's end, but no later than about 14.5 s into it, so
    pairing it with the match's end in the clip misplaces the track's start by
    up to several seconds.
    """
    track_end_ms = integer(music.get("db_end_time_offset_ms"))
    clip_end_ms = integer(music.get("sample_end_time_offset_ms"))
    if track_end_ms is None or clip_end_ms is None:
        return integer(music.get("play_offset_ms")), None
    return track_end_ms, clip_end_ms


def status_code(payload: dict[str, Any]) -> int | None:
    return integer(as_object(payload.get("status")).get("code"))


_COOL_OFF_S = 600.0
"""Long enough to stop calling a service that said no, short enough that a lifted limit
is picked up the same evening. A refusal's ``Retry-After`` replaces it."""

_QPS_COOL_OFF_S = 60.0
"""A limit on calls a second clears once whatever else uses the key pauses. A refusal
spends no attempt, so a shorter cool-off would send clips without bound until then."""
