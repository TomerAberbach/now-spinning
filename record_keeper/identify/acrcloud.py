"""ACRCloud Identification API client.

Sign and POST directly instead of using the official ``pyacrcloud`` SDK, a
compiled C extension awkward to build on ARM / Raspberry Pi; the HTTP
contract is small and stable.

"Nothing matched" and "the service is refusing us" arrive the same way — a
status code in an otherwise-fine 200 response — and only the first is a normal
part of playing records. Rejections are logged for what they are and put the
client on a cool-off, so an exhausted quota or a rotated key doesn't spend
every track's whole identify budget on calls that cannot succeed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any, cast

import httpx2

from .. import journal
from ..config import AcrConfig
from ..http import OwnedClient
from ..journal import records


@dataclass(frozen=True)
class Identification:
    """The parsed, relevant subset of an ACRCloud identify response."""

    title: str
    artist: str
    album: str | None
    acrid: str | None
    duration_ms: int | None
    play_offset_ms: int | None
    score: float | None


_ENDPOINT = "/v1/identify"
_DATA_TYPE = "audio"
_SIGNATURE_VERSION = "1"

# Status codes that are answers, not failures: the request was served and the
# audio simply didn't match anything.
_SUCCESS = 0
_NO_RESULT = 1001
# Codes for audio ACR couldn't work with (unusable recording, no fingerprint).
# Ours to fix by sampling again, so they don't trigger a cool-off.
_AUDIO_REJECTED = frozenset({2004, 2005, 3014})
# Stands in for the status code of a response too malformed to carry one.
_NO_CODE = -1

# How long to stop calling after ACR refuses us: a quota or rate limit that
# needs time to reset, credentials that need a human. Long enough not to keep
# calling a service that has said no, short enough that a lifted limit is picked
# up the same evening.
_COOL_OFF_S = 600.0


def build_signature(access_key: str, access_secret: str, timestamp: str) -> str:
    """Return the base64 HMAC-SHA1 signature for an identify request.

    String-to-sign is the documented newline-joined tuple:
    ``POST\\n/v1/identify\\n{access_key}\\naudio\\n1\\n{timestamp}``.
    """
    string_to_sign = "\n".join(
        ["POST", _ENDPOINT, access_key, _DATA_TYPE, _SIGNATURE_VERSION, timestamp]
    )
    digest = hmac.new(
        access_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _fields(value: Any) -> dict[str, Any]:
    """A JSON object as one; anything else as empty."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def refused(payload: dict[str, Any]) -> tuple[int, str] | None:
    """The (code, message) of a response ACR refused to serve, else ``None``.

    A no-match and a rejected clip are answers about the audio. Anything else
    non-zero — an exhausted quota, a rate limit, a key that no longer works,
    a server error — means the request never got as far as the fingerprint,
    and calling again with different audio won't help.
    """
    status: dict[str, Any] = payload.get("status") or {}
    code = status.get("code")
    if code in (_SUCCESS, _NO_RESULT) or code in _AUDIO_REJECTED:
        return None
    # A body malformed enough to carry no code is still not an answer.
    reported = code if isinstance(code, int) else _NO_CODE
    return (reported, str(status.get("msg", "")))


def parse_response(payload: dict[str, Any]) -> Identification | None:
    """Parse an ACR identify JSON response into an :class:`Identification`.

    Return ``None`` for "no result" (status code 1001) or any non-success
    status.
    """
    status: dict[str, Any] = payload.get("status") or {}
    if status.get("code") != _SUCCESS:
        return None

    metadata: dict[str, Any] = payload.get("metadata") or {}
    music_list: list[dict[str, Any]] = metadata.get("music") or []
    if not music_list:
        return None

    music = music_list[0]
    artists: list[dict[str, Any]] = music.get("artists") or []
    artist = ", ".join(a.get("name", "") for a in artists if a.get("name")).strip()

    return Identification(
        title=(music.get("title") or "").strip(),
        artist=artist,
        album=_fields(music.get("album")).get("name"),
        acrid=music.get("acrid"),
        duration_ms=music.get("duration_ms"),
        play_offset_ms=music.get("play_offset_ms"),
        score=music.get("score"),
    )


class AcrClient:
    """Thin signed client over the ACRCloud identify endpoint."""

    def __init__(
        self,
        config: AcrConfig,
        access_key: str,
        access_secret: str,
        *,
        client: httpx2.AsyncClient | None = None,
    ):
        if not access_key or not access_secret:
            raise ValueError("ACR_ACCESS_KEY and ACR_ACCESS_SECRET are required")
        self._access_key = access_key
        self._access_secret = access_secret
        self._url = f"https://{config.host}{_ENDPOINT}"
        self._http = OwnedClient(client, timeout_s=config.timeout_s)
        self._cool_off_until = 0.0

    async def aclose(self) -> None:
        """Release the connection pool, leaving nothing open at exit."""
        await self._http.aclose()

    @property
    def cool_off_remaining_s(self) -> float:
        """Seconds until identification resumes; 0 when it isn't cooling off.

        ACR has refused us and no call will be made until this runs out, which
        a caller rationing identify attempts needs to know: an attempt spent
        here reaches nothing.
        """
        return max(0.0, self._cool_off_until - time.monotonic())

    async def identify(
        self, wav_bytes: bytes, *, timestamp: str | None = None
    ) -> Identification | None:
        """Identify a WAV clip. Returns ``None`` on no-match or soft errors.

        Awaited from the analysis loop, so the upload and the wait for a
        fingerprint happen while the loop goes on measuring audio.
        """
        if self.cool_off_remaining_s > 0:
            return None
        timestamp = timestamp or str(int(time.time()))
        signature = build_signature(self._access_key, self._access_secret, timestamp)
        data = {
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
            response = await self._http.client.post(self._url, data=data, files=files)
            response.raise_for_status()
            payload = response.json()
        except (httpx2.HTTPError, ValueError) as error:
            # Network error or unparseable body: treat as no-result (soft).
            self._journal_response(started, matched=False, raw={"error": repr(error)})
            return None
        rejection = refused(payload)
        if rejection is not None:
            self._journal_response(started, matched=False, raw=payload)
            self._begin_cool_off(*rejection)
            return None
        ident = parse_response(payload)
        # The whole body, not just the parsed subset: it is small, and it
        # carries the fields the parser ignores today.
        self._journal_response(started, matched=ident is not None, raw=payload)
        return ident

    @staticmethod
    def _journal_response(
        started: float, *, matched: bool, raw: dict[str, Any]
    ) -> None:
        journal.write(
            records.IdentifyResponse(
                matched=matched,
                latency_ms=int((time.monotonic() - started) * 1000),
                raw=raw,
            )
        )

    def _begin_cool_off(self, code: int, message: str) -> None:
        journal.write(
            records.IdentifyRefused(code=code, detail=message, cool_off_s=_COOL_OFF_S)
        )
        self._cool_off_until = time.monotonic() + _COOL_OFF_S
