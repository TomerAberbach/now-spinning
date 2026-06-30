"""ACRCloud Identification API client.

We sign and POST the request directly with ``requests`` rather than use the
official ``pyacrcloud`` SDK: the SDK is a compiled C extension, awkward to
build on ARM / Raspberry Pi, and the HTTP contract here is small and stable.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import requests

from ..config import AcrConfig
from ..models import Identification

_ENDPOINT = "/v1/identify"
_DATA_TYPE = "audio"
_SIGNATURE_VERSION = "1"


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


def _extract_external(music: dict) -> dict[str, str]:
    """Pull stream/MBID links out of ACR's ``external_metadata`` block."""
    external: dict[str, str] = {}
    meta = music.get("external_metadata") or {}

    spotify = ((meta.get("spotify") or {}).get("track") or {}).get("id")
    if spotify:
        external["spotify"] = f"https://open.spotify.com/track/{spotify}"

    deezer = ((meta.get("deezer") or {}).get("track") or {}).get("id")
    if deezer:
        external["deezer"] = f"https://www.deezer.com/track/{deezer}"

    musicbrainz = meta.get("musicbrainz")
    if isinstance(musicbrainz, list) and musicbrainz:
        mbid = musicbrainz[0].get("id")
        if mbid:
            external["musicbrainz"] = f"https://musicbrainz.org/recording/{mbid}"

    return external


def parse_response(payload: dict) -> Identification | None:
    """Parse an ACR identify JSON response into an :class:`Identification`.

    Returns ``None`` for "no result" (status code 1001) or any non-success
    status, leaving the caller to handle the missing identification.
    """
    status = payload.get("status", {})
    if status.get("code") != 0:
        return None

    music_list = (payload.get("metadata") or {}).get("music") or []
    if not music_list:
        return None

    music = music_list[0]
    artists = music.get("artists") or []
    artist = ", ".join(a.get("name", "") for a in artists if a.get("name")).strip()

    return Identification(
        title=(music.get("title") or "").strip(),
        artist=artist,
        album=(music.get("album") or {}).get("name"),
        acrid=music.get("acrid"),
        duration_ms=music.get("duration_ms"),
        play_offset_ms=music.get("play_offset_ms"),
        score=music.get("score"),
        external=_extract_external(music),
    )


class AcrClient:
    """Thin signed client over the ACRCloud identify endpoint."""

    def __init__(self, config: AcrConfig, access_key: str, access_secret: str):
        if not access_key or not access_secret:
            raise ValueError("ACR_ACCESS_KEY and ACR_ACCESS_SECRET are required")
        self._config = config
        self._access_key = access_key
        self._access_secret = access_secret
        self._url = f"https://{config.host}{_ENDPOINT}"

    def identify(
        self, wav_bytes: bytes, *, timestamp: str | None = None
    ) -> Identification | None:
        """Identify a WAV clip. Returns ``None`` on no-match or soft errors."""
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
        try:
            response = requests.post(
                self._url, data=data, files=files, timeout=self._config.timeout_s
            )
            response.raise_for_status()
            return parse_response(response.json())
        except (requests.RequestException, ValueError):
            # Network error or unparseable body: treat as no-result (soft).
            return None
