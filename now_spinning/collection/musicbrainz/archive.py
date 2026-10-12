"""The Cover Art Archive, where MusicBrainz keeps the images of what it files,
each labelled with what it shows."""

from __future__ import annotations

from typing import Literal

import httpx2

from ...config import MusicBrainzConfig
from ...http import open_client
from ..source import WorkSourceUnavailable

Entity = Literal["release", "release-group"]


class CoverArtArchive:
    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)

    async def front(self, entity: Entity, mbid: str) -> bytes | None:
        """The front cover filed for ``mbid``, or None where none is. A release
        group's is the one its editors chose from its releases."""
        path = f"/{entity}/{mbid}/front-{FRONT_PX}"
        try:
            # The archive answers with a redirect to the file's host.
            response = await self._client.get(
                f"{_BASE_URL}{path}", follow_redirects=True
            )
        except httpx2.TransportError as error:
            raise WorkSourceUnavailable(f"unreachable: {path}") from error
        if response.status_code == _NOT_FOUND:
            return None
        if response.is_server_error:
            # The file host also answers so for an item the archive still
            # lists but no longer serves, which only a later try tells apart
            # from an outage.
            raise WorkSourceUnavailable(f"answered {response.status_code}: {path}")
        response.raise_for_status()
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


FRONT_PX = 1200
"""The largest thumbnail the archive serves. The original can be a scan of tens of
megabytes."""

_BASE_URL = "https://coverartarchive.org"

_NOT_FOUND = 404
