"""ACRCloud Identification API client.

Sign and POST directly instead of using the official ``pyacrcloud`` SDK, a
compiled C extension awkward to build on ARM / Raspberry Pi; the HTTP
contract is small and stable.

"Nothing matched" and "the service is refusing us" arrive the same way — a
status code in an otherwise-fine 200 response — and only the first is a normal
part of playing records. Rejections are logged for what they are and put the
client on a cool-off, so an exhausted quota or a rotated key doesn't use up
every track's identify attempts on calls that cannot succeed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time
from typing import Any, cast

import httpx2

from .. import journal
from ..config import IdentifyConfig
from ..http import OwnedClient
from ..journal import entries
from .identification import (
    ClipUnusable,
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    NoMatch,
    Refused,
    Unreachable,
)

# The region host to sign against when ``ACR_HOST`` says nothing. A project
# in another region answers only on its own.
DEFAULT_HOST = "identify-us-west-2.acrcloud.com"

_ENDPOINT = "/v1/identify"
_DATA_TYPE = "audio"
_SIGNATURE_VERSION = "1"

# Status codes that are answers, not failures: the request was served and the
# audio simply didn't match anything.
_SUCCESS = 0
_NO_RESULT = 1001
# Codes for audio ACR couldn't work with (unusable recording, no fingerprint).
# Ours to fix with a fresh clip, so they don't trigger a cool-off.
_AUDIO_REJECTED = frozenset({2004, 2005, 3014})
# Stands in for the status code of a response too malformed to carry one.
_NO_CODE = -1
# HTTP statuses that mean the same as an in-body refusal: the request was
# turned away rather than served. A key that needs rotating and an exhausted
# quota arrive this way when ACR answers at the protocol level instead of in
# the body. Everything else — 5xx above all — is worth retrying sooner.
_REFUSING_STATUSES = frozenset({401, 403, 429})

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


def status_code(payload: dict[str, Any]) -> int | None:
    """The status code ACR answered with, or ``None`` if it sent none.

    A body carrying no integer code is not an answer about anything: it is a
    response we cannot read, which is a different thing from a service that
    read the request and turned it down.
    """
    status: dict[str, Any] = payload.get("status") or {}
    code = status.get("code")
    return code if isinstance(code, int) else None


def refused(payload: dict[str, Any]) -> tuple[int, str] | None:
    """The (code, message) of a response ACR refused to serve, else ``None``.

    A no-match and a rejected clip are answers about the audio. Anything else
    non-zero — an exhausted quota, a rate limit, a key that no longer works,
    a server error — means the request never got as far as the fingerprint,
    and calling again with different audio won't help.
    """
    code = status_code(payload)
    if code is None or code in (_SUCCESS, _NO_RESULT) or code in _AUDIO_REJECTED:
        return None
    status: dict[str, Any] = payload.get("status") or {}
    return (code, str(status.get("msg", "")))


def _audio_rejection(payload: dict[str, Any]) -> int | None:
    """The code of a clip ACR could not fingerprint, else ``None``.

    Distinct from a no-match: nothing was wrong with the request, and the
    answer is about this clip rather than about the recording it holds.
    """
    status: dict[str, Any] = payload.get("status") or {}
    code = status.get("code")
    return code if code in _AUDIO_REJECTED else None


def _recording(music: dict[str, Any]) -> Identification:
    """One entry of ACR's music list as an :class:`Identification`."""
    artists: list[dict[str, Any]] = music.get("artists") or []
    artist = ", ".join(a.get("name", "") for a in artists if a.get("name")).strip()

    return Identification(
        title=(music.get("title") or "").strip(),
        artist=artist,
        album=_fields(music.get("album")).get("name"),
        fingerprint_id=music.get("acrid"),
        duration_ms=music.get("duration_ms"),
        play_offset_ms=music.get("play_offset_ms"),
        confidence=music.get("score"),  # "score" is ACR's name on the wire
        sample_end_ms=music.get("sample_end_time_offset_ms"),
    )


def parse_response(payload: dict[str, Any]) -> tuple[Identification, ...]:
    """Parse an ACR identify JSON response into its ranked candidates.

    Empty for "no result" (status code 1001) or any non-success status.

    Every candidate, in ACR's own order, rather than the one it ranked
    first: its score measures the audio alone, so a cue from a deluxe
    edition can outrank the pressing on the shelf by a point or two. Each
    candidate carries its own play offset and duration, which is why the
    one that resolves to a release must be carried forward whole rather
    than folded into the top-ranked one's timing.
    """
    status: dict[str, Any] = payload.get("status") or {}
    if status.get("code") != _SUCCESS:
        return ()

    metadata: dict[str, Any] = payload.get("metadata") or {}
    music_list: list[dict[str, Any]] = metadata.get("music") or []
    return tuple(_recording(music) for music in music_list)


class AcrClient(Identifier):
    """Thin signed client over the ACRCloud identify endpoint."""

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
        # The refusal in force, and until when. Kept so a call made during a
        # cool-off can report the same refusal that started it.
        self._cool_off_until = 0.0
        self._refused_code = _NO_CODE
        self._refused_detail = ""

    async def aclose(self) -> None:
        """Release the connection pool, leaving nothing open at exit."""
        await self._http.aclose()

    @property
    def _cool_off_remaining_s(self) -> float:
        """Seconds until this client will call again; 0 when it is free to."""
        return max(0.0, self._cool_off_until - time.monotonic())

    async def identify(self, wav_bytes: bytes, /) -> IdentifyOutcome:
        """Identify a WAV clip, saying which of the five ways it ended.

        Awaited from the analysis loop, so the upload and the wait for a
        fingerprint happen while the loop goes on measuring audio.
        """
        cooling_off = self._cool_off_remaining_s
        if cooling_off > 0:
            # Still refusing us from an earlier answer. Say so rather than
            # returning quietly, so the caller can tell a call it never made
            # from a clip that reached the service and matched nothing.
            return Refused(
                code=self._refused_code,
                detail=self._refused_detail,
                retry_after_s=cooling_off,
            )
        timestamp = str(int(time.time()))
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
            # The whole exchange, not each phase of it: httpx bounds
            # connecting, writing, reading and pooling separately, so a
            # request that keeps barely making progress outlives `timeout_s`
            # several times over without any one phase expiring. This is also
            # what bounds a client the caller supplied, which carries whatever
            # deadline it was built with.
            async with asyncio.timeout(self._timeout_s):
                response = await self._http.client.post(
                    self._url, data=data, files=files
                )
                response.raise_for_status()
                payload = response.json()
        except httpx2.HTTPStatusError as error:
            self._journal_response(started, matched=False, raw={"error": repr(error)})
            status = error.response.status_code
            if status in _REFUSING_STATUSES:
                # Turned away, just at the protocol level rather than in the
                # body. Calling again with a different clip changes nothing.
                return self._begin_cool_off(status, f"HTTP {status}")
            return Unreachable(error=repr(error))
        except (httpx2.HTTPError, ValueError, TimeoutError) as error:
            # The call never got as far as an answer: the network, a body that
            # isn't JSON, or too long.
            self._journal_response(started, matched=False, raw={"error": repr(error)})
            return Unreachable(error=repr(error))
        if status_code(payload) is None:
            # A 200 whose body carries no code we can read. Not an answer, and
            # not a refusal either: treating it as one would stop
            # identification for ten minutes over a garbled response.
            self._journal_response(started, matched=False, raw=payload)
            return Unreachable(error="no status code in response")
        rejection = refused(payload)
        if rejection is not None:
            self._journal_response(started, matched=False, raw=payload)
            return self._begin_cool_off(*rejection)
        candidates = parse_response(payload)
        # The whole body, not just the parsed subset: it is small, and it
        # carries the fields the parser ignores today.
        self._journal_response(started, matched=bool(candidates), raw=payload)
        if candidates:
            return Matched(identifications=candidates)
        unusable = _audio_rejection(payload)
        return NoMatch() if unusable is None else ClipUnusable(code=unusable)

    @staticmethod
    def _journal_response(
        started: float, *, matched: bool, raw: dict[str, Any]
    ) -> None:
        journal.write(
            entries.IdentifyResponse(
                matched=matched,
                latency_ms=int((time.monotonic() - started) * 1000),
                raw=raw,
            )
        )

    def _begin_cool_off(self, code: int, message: str) -> Refused:
        """Stop calling for a while, and report the refusal that caused it.

        The deadline is kept here rather than left to the caller because a
        refusal reaches the caller as an answer, and an answer can be thrown
        away — a gap cancels the call it belonged to, a needle drop makes it
        stale. Whatever happens to it, this client has been told no and must
        not ask again.
        """
        journal.write(
            entries.IdentifyRefused(code=code, detail=message, cool_off_s=_COOL_OFF_S)
        )
        self._cool_off_until = time.monotonic() + _COOL_OFF_S
        self._refused_code = code
        self._refused_detail = message
        return Refused(code=code, detail=message, retry_after_s=_COOL_OFF_S)
