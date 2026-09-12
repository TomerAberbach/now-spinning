from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any

import httpx2

from .. import journal
from ..config import IdentifyConfig
from ..files import as_object
from ..http import OwnedClient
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

# A project in another region answers only on its own host.
DEFAULT_HOST = "identify-us-west-2.acrcloud.com"

_ENDPOINT = "/v1/identify"
_DATA_TYPE = "audio"
_SIGNATURE_VERSION = "1"

_SUCCESS = 0
_NO_RESULT = 1001
# Codes for a clip ACR could not fingerprint. A fresh clip fixes those, so they
# start no cool-off.
_AUDIO_REJECTED = frozenset({2004, 2005, 3014})
# HTTP refusals meaning the same as an in-body one. A 5xx is worth retrying
# sooner.
_REFUSING_STATUSES = frozenset({401, 403, 429})

# Long enough to stop calling a service that said no, short enough that a
# lifted limit is picked up the same evening.
_COOL_OFF_S = 600.0


@dataclass(frozen=True)
class _CoolOff:
    refused: Refused
    until: float

    def in_force(self, now: float) -> Refused | None:
        remaining = self.until - now
        if remaining <= 0:
            return None
        return Refused(
            code=self.refused.code,
            detail=self.refused.detail,
            retry_after_s=remaining,
        )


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


def status_code(payload: dict[str, Any]) -> int | None:
    status: dict[str, Any] = payload.get("status") or {}
    code = status.get("code")
    return code if isinstance(code, int) else None


def refused(payload: dict[str, Any]) -> tuple[int, str] | None:
    code = status_code(payload)
    if code is None or code in (_SUCCESS, _NO_RESULT) or code in _AUDIO_REJECTED:
        return None
    status: dict[str, Any] = payload.get("status") or {}
    return (code, str(status.get("msg", "")))


def _audio_rejection(payload: dict[str, Any]) -> int | None:
    code = status_code(payload)
    return code if code in _AUDIO_REJECTED else None


def _identification(music: dict[str, Any]) -> Identification:
    artist_payloads: list[dict[str, Any]] = music.get("artists") or []
    artist = ", ".join(
        artist_payload.get("name", "")
        for artist_payload in artist_payloads
        if artist_payload.get("name")
    ).strip()

    return Identification(
        title=(music.get("title") or "").strip(),
        artist=artist,
        album=as_object(music.get("album")).get("name"),
        fingerprint_id=music.get("acrid"),
        duration_ms=music.get("duration_ms"),
        play_offset_ms=music.get("play_offset_ms"),
        confidence=music.get("score"),
        sample_end_ms=music.get("sample_end_time_offset_ms"),
    )


def parse_response(payload: dict[str, Any]) -> tuple[Identification, ...]:
    if status_code(payload) != _SUCCESS:
        return ()

    metadata: dict[str, Any] = payload.get("metadata") or {}
    music_list: list[dict[str, Any]] = metadata.get("music") or []
    return tuple(_identification(music) for music in music_list)


class AcrCloudIdentifier(Identifier):
    def __init__(
        self,
        config: IdentifyConfig,
        access_key: str,
        access_secret: str,
        *,
        host: str | None = None,
        client: httpx2.AsyncClient | None = None,
    ):
        if not access_key or not access_secret:
            raise ValueError("ACR_ACCESS_KEY and ACR_ACCESS_SECRET are required")
        self._access_key = access_key
        self._access_secret = access_secret
        self._url = f"https://{host or DEFAULT_HOST}{_ENDPOINT}"
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)
        self._timeout_s = config.timeout_s
        self._cool_off: _CoolOff | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome:
        if self._cool_off is not None:
            still_refused = self._cool_off.in_force(time.monotonic())
            if still_refused is not None:
                return still_refused
        timestamp = str(int(time.time()))
        signature = build_signature(self._access_key, self._access_secret, timestamp)
        form_fields = {
            "access_key": self._access_key,
            "sample_bytes": str(len(wav_bytes)),
            "timestamp": timestamp,
            "signature": signature,
            "data_type": _DATA_TYPE,
            "signature_version": _SIGNATURE_VERSION,
        }
        files = {"sample": ("sample.wav", wav_bytes, "audio/wav")}
        started = time.monotonic()
        try:
            # Bounds the whole exchange: httpx times each phase separately, so a
            # request that keeps barely making progress outlives ``timeout_s``
            # several times over.
            async with asyncio.timeout(self._timeout_s):
                response = await self._http.client.post(
                    self._url, data=form_fields, files=files
                )
                response.raise_for_status()
                payload = response.json()
        except httpx2.HTTPStatusError as error:
            self._journal_response(
                started, matched=False, payload={"error": repr(error)}
            )
            status = error.response.status_code
            if status in _REFUSING_STATUSES:
                return self._begin_cool_off(status, f"HTTP {status}")
            return Unreachable(error=repr(error))
        except (httpx2.HTTPError, ValueError, TimeoutError) as error:
            self._journal_response(
                started, matched=False, payload={"error": repr(error)}
            )
            return Unreachable(error=repr(error))
        # A 200 with no readable code is not a refusal: treating it as one
        # stops identification for the whole cool-off over a garbled body.
        if status_code(payload) is None:
            self._journal_response(started, matched=False, payload=payload)
            return Unreachable(error="no status code in response")
        refusal_code_and_detail = refused(payload)
        if refusal_code_and_detail is not None:
            self._journal_response(started, matched=False, payload=payload)
            return self._begin_cool_off(*refusal_code_and_detail)
        identifications = parse_response(payload)
        self._journal_response(started, matched=bool(identifications), payload=payload)
        if identifications:
            return Recognized(identifications=identifications)
        unusable_code = _audio_rejection(payload)
        return (
            Unrecognized()
            if unusable_code is None
            else ClipUnusable(code=unusable_code)
        )

    @staticmethod
    def _journal_response(
        started: float, *, matched: bool, payload: dict[str, Any]
    ) -> None:
        journal.write(
            entries.IdentifyResponse(
                matched=matched,
                latency_ms=int((time.monotonic() - started) * 1000),
                raw=payload,
            )
        )

    def _begin_cool_off(self, code: int, message: str) -> Refused:
        journal.write(
            entries.IdentifyRefused(code=code, detail=message, cool_off_s=_COOL_OFF_S)
        )
        refused = Refused(code=code, detail=message, retry_after_s=_COOL_OFF_S)
        self._cool_off = _CoolOff(refused, until=time.monotonic() + _COOL_OFF_S)
        return refused
