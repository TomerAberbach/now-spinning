"""The Discogs collection as a source of releases.

:class:`DiscogsSource` is the :class:`~..source.ReleaseSource` a running
session fetches from, and its two passes are the whole of it: a full pass
pages every configured collection and fetches every vinyl release on it, and
a targeted pass reads the newest page alone, for a record bought since the
last full one. ``api.py`` is the transport and the pacing, and
``documents.py`` is what the documents mean. Nothing about the cache is
here: where a fetch is kept is ``cache.py``'s business.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx2

from ...config import DiscogsConfig
from ...files import as_object
from ..release import Release
from ..source import AsPublished, ReleaseSource
from .api import Api, RateLimit, opened
from .documents import (
    UnexpectedPayload,
    build_tracks,
    formats_are_vinyl,
    normalize_release,
    parse_duration_ms,
    required_listing,
)

__all__ = [
    "DiscogsSource",
    "RateLimit",
    "UnexpectedPayload",
    "build_tracks",
    "parse_duration_ms",
]


class DiscogsSource(ReleaseSource):
    """The Discogs collection as somewhere to fetch releases from.

    One object rather than two functions each taking the same credentials,
    so whatever keeps a collection current holds the library it is fetching
    from instead of the settings it would need to go and find one.
    """

    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._config = config
        self._token = token
        self._client = client
        self._rate_limit = rate_limit

    async def fetch_all(self) -> AsPublished:
        """Page each configured collection and normalize every release."""
        async with opened(
            self._config, self._token, self._client, self._rate_limit
        ) as api:
            releases: list[Release] = []
            seen: set[int] = set()
            for username in await self._usernames(api):
                async for item in _every_page(api, username):
                    release = await _release_if_new(api, item, seen)
                    if release is not None:
                        releases.append(release)
            return AsPublished(releases)

    async def fetch_added(self, known_ids: set[int]) -> list[Release]:
        """Normalize the collection's newest additions that aren't already known.

        A full fetch costs one request per release, which answers "did
        anything change anywhere" but takes a minute to answer "is the record
        on the turntable one I just bought". Sorting newest-first puts every
        addition on the first page, so this costs one listing request per
        collection plus one per new record: an answer while the first track
        is still playing.
        """
        async with opened(
            self._config, self._token, self._client, self._rate_limit
        ) as api:
            releases: list[Release] = []
            seen = set(known_ids)
            for username in await self._usernames(api):
                for item in await _newest_page(api, username):
                    release = await _release_if_new(api, item, seen)
                    if release is not None:
                        releases.append(release)
            return releases

    async def _usernames(self, api: Api) -> list[str]:
        """The collections to merge: those configured, or the token's own.

        A household can have one collection per person, and a release owned
        by more than one of them is kept once.
        """
        return self._config.usernames or [await api.identity()]


async def _release_if_new(
    api: Api, item: dict[str, Any], seen: set[int]
) -> Release | None:
    """Fetch and normalize one listed release, or skip it.

    Skipped when it has been seen or isn't vinyl. The format comes from the
    listing entry, so a CD costs nothing: the tracklist a release is wanted
    for is the request, and the listing carries no tracklist.
    """
    info = as_object(item.get("basic_information"))
    release_id = info.get("id")
    if not isinstance(release_id, int):
        raise UnexpectedPayload("a listed release has no ID")
    if release_id in seen:
        return None
    if not formats_are_vinyl(info.get("formats")):
        return None
    seen.add(release_id)
    release = await api.release(release_id)
    return normalize_release(release, item, await _master(api, release))


async def _master(api: Api, release: dict[str, Any]) -> dict[str, Any] | None:
    """The master release this pressing belongs to, where it belongs to one.

    A second request per release, which doubles what a full pass costs. It
    buys the only date that is about the record rather than about the copy
    of it on the shelf: half a shelf of reissues is dated by its pressings
    otherwise, and a 2023 cut of a 1956 session looks newer than everything.
    """
    master_id = release.get("master_id")
    if not isinstance(master_id, int) or master_id <= 0:
        return None
    return await api.master(master_id)


async def _every_page(api: Api, username: str) -> AsyncIterator[dict[str, Any]]:
    """Every item of a user's collection, a page at a time."""
    page = 1
    while True:
        payload = await api.collection_page(username, page=page, newest_first=False)
        for item in required_listing(payload.get("releases"), "the collection page"):
            yield as_object(item)
        pages = as_object(payload.get("pagination")).get("pages") or 1
        if page >= int(pages):
            return
        page += 1


async def _newest_page(api: Api, username: str) -> list[dict[str, Any]]:
    """The newest page of a user's collection, sorted by when it was added."""
    payload = await api.collection_page(username, page=1, newest_first=True)
    listing = required_listing(payload.get("releases"), "the collection page")
    return [as_object(item) for item in listing]
