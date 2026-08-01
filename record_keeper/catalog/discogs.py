"""Fetch and cache the configured Discogs collections.

On startup we page each collection, fetch each release's tracklist, and cache
the normalized result to a JSON file (refreshed on a configurable interval).
Everything Discogs-shaped lives here — its API, its disambiguation suffixes,
its format entries — and matching against what comes back does not.
"""

from __future__ import annotations

import json
import re
import time
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

from .. import journal
from ..config import DiscogsConfig
from ..files import write_json
from ..journal import records
from .release import Release, Track
from .source import ReleaseSource
from .tracklist import build_tracks


def _release_from_dict(data: dict[str, Any]) -> Release:
    tracks = tuple(
        Track(
            position=t["position"],
            index=t["index"],
            title=t["title"],
            duration_ms=t["duration_ms"],
        )
        for t in data["tracks"]
    )
    return Release(
        discogs_id=data["discogs_id"],
        title=data["title"],
        artist=data["artist"],
        tracks=tracks,
        cover_image=data.get("cover_image"),
    )


def save_cache(path: Path, releases: list[Release], usernames: list[str]) -> None:
    """Persist the fetched collection, best effort.

    The cache only saves the next startup a fetch, so a filesystem that won't
    take it (a read-only SD card, a full one) costs nothing this session and
    must not cost the session itself.
    """
    payload = {
        "fetched_at": time.time(),
        "usernames": usernames,
        "releases": [asdict(r) for r in releases],
    }
    try:
        write_json(path, payload)
    except OSError as error:
        journal.write(
            records.CollectionCacheUnwritable(
                path=str(path), error=repr(error), traceback=traceback.format_exc()
            )
        )


def load_cache(
    path: Path, ttl_hours: float, usernames: list[str]
) -> list[Release] | None:
    """Return cached releases if the file exists, is within its TTL, and was
    fetched for the same set of collections (a usernames edit takes effect
    immediately instead of waiting out the TTL)."""
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        age_hours = (time.time() - payload.get("fetched_at", 0)) / 3600.0
        if age_hours > ttl_hours:
            return None
        if payload.get("usernames", []) != usernames:
            return None
        return [_release_from_dict(r) for r in payload.get("releases", [])]
    except (json.JSONDecodeError, OSError, KeyError, TypeError):
        # Unreadable or schema-mismatched cache: fall back to a live fetch.
        return None


# Discogs disambiguates same-named artists with a numeric suffix: "Couch (15)"
# is the 15th artist named Couch. Nothing outside Discogs knows that suffix, so
# it must not reach matching, search terms, or webhook payloads.
_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)$")


def _normalize_artist(name: str) -> str:
    """Strip Discogs's same-name disambiguation suffix from each artist.

    "Couch (15)" -> "Couch"; applied per comma-separated credit.
    """
    parts = (_DISAMBIGUATION_RE.sub("", part.strip()) for part in name.split(","))
    return ", ".join(part for part in parts if part)


def _fields(value: Any) -> dict[str, Any]:
    """A JSON object as one; anything else as empty."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _primary_artist(discogs_release: Any) -> str:
    artists: list[Any] = getattr(discogs_release, "artists", None) or []
    names = (getattr(a, "name", "") for a in artists)
    return _normalize_artist(", ".join(n for n in names if n))


def _cover_image(discogs_release: Any) -> str | None:
    images: list[Any] = getattr(discogs_release, "images", None) or []
    for image in images:
        uri = _fields(image).get("uri")
        if uri:
            return uri
    return None


def _raw_tracklist(discogs_release: Any) -> list[dict[str, Any]]:
    """Pull the position/title/duration fields ``build_tracks`` consumes."""
    tracklist: list[Any] = getattr(discogs_release, "tracklist", None) or []
    return [
        {
            "position": getattr(t, "position", ""),
            "title": getattr(t, "title", ""),
            "duration": getattr(t, "duration", ""),
        }
        for t in tracklist
    ]


def _formats_are_vinyl(formats: Any) -> bool:
    listed: list[Any] = formats or []
    return any(_fields(f).get("name") == "Vinyl" for f in listed)


def _is_vinyl(discogs_release: Any) -> bool:
    """True when any of the release's formats is Vinyl.

    Collections mix formats (CD + LP of the same album); only vinyl can be
    on the turntable, and a CD entry brings digital-style tracklists (no
    sides, often no durations) that leave the timing model without what it
    depends on.
    """
    return _formats_are_vinyl(getattr(discogs_release, "formats", None))


def _normalize_release(discogs_release: Any) -> Release:
    """Convert one ``discogs_client`` release to our :class:`Release`."""
    return Release(
        discogs_id=discogs_release.id,
        title=getattr(discogs_release, "title", ""),
        artist=_primary_artist(discogs_release),
        tracks=build_tracks(_raw_tracklist(discogs_release)),
        cover_image=_cover_image(discogs_release),
    )


def fetch_collection(config: DiscogsConfig, token: str) -> list[Release]:
    """Page each configured Discogs collection and normalize every release.

    ``config.usernames`` lists the collections to merge (a household can have
    one per person); empty means the token's own collection. A release owned
    by more than one person is kept once. Uses ``python3-discogs-client``; its
    built-in throttling respects the 60 req/min cap. Imported lazily so tests
    and the cache path don't need the dependency installed.
    """
    _, users = _client_and_users(config, token)

    releases: list[Release] = []
    seen: set[int] = set()
    for user in users:
        for item in user.collection_folders[0].releases:
            release = item.release
            if release.id in seen or not _is_vinyl(release):
                continue
            seen.add(release.id)
            releases.append(_normalize_release(release))
    return releases


def _client_and_users(config: DiscogsConfig, token: str) -> tuple[Any, list[Any]]:
    import discogs_client

    client: Any = discogs_client.Client(config.user_agent, user_token=token)
    users: list[Any] = (
        [client.user(name) for name in config.usernames]
        if config.usernames
        else [client.identity()]
    )
    return client, users


# One listing page is 100 items; a session's worth of new additions is a
# handful, so the newest page always covers them.
_ADDITIONS_PAGE = (
    "/collection/folders/0/releases?sort=added&sort_order=desc&per_page=100"
)


def fetch_new_releases(
    config: DiscogsConfig, token: str, known_ids: set[int]
) -> list[Release]:
    """Normalize the collection's newest additions that aren't already known.

    A full fetch costs one request per release, which answers "did anything
    change anywhere" but takes a minute to answer "is the record on the
    turntable one I just bought". Sorting newest-first puts every addition on
    the first page, so this costs one listing request per collection plus one
    per genuinely-new record — an answer while the first track is still
    playing.

    Format comes from the listing itself, so a newly-added CD costs nothing.
    """
    client, users = _client_and_users(config, token)

    releases: list[Release] = []
    seen: set[int] = set(known_ids)
    for user in users:
        listed = _newest_page(client, user.username)
        for item in listed:
            info: dict[str, Any] = item.get("basic_information") or {}
            release_id = info.get("id")
            if release_id is None or release_id in seen:
                continue
            if not _formats_are_vinyl(info.get("formats")):
                continue
            seen.add(release_id)
            releases.append(_normalize_release(client.release(release_id)))
    return releases


class AsPublished(tuple[Release, ...]):
    """Releases exactly as Discogs published them, before anything overlays them.

    A type of its own because a report on what the observed durations and the
    published ones disagree about is worthless run against a tracklist the
    observed ones have already filled in: it would find agreement everywhere
    and say the collection needs no fixing. Only a fetch produces one, so the
    overlaid view cannot be passed by mistake.
    """


class DiscogsLibrary(ReleaseSource):
    """The Discogs collection as somewhere to fetch releases from and keep them.

    One object rather than three functions each taking the same credentials,
    so whatever keeps a collection current holds the library it is refreshing
    from instead of the settings it would need to go and find one.
    """

    def __init__(self, config: DiscogsConfig, token: str):
        self._config = config
        self._token = token

    def fetch_all(self) -> list[Release]:
        return fetch_collection(self._config, self._token)

    def fetch_added(self, known_ids: set[int]) -> list[Release]:
        return fetch_new_releases(self._config, self._token, known_ids)

    def save(self, releases: list[Release]) -> None:
        save_cache(self._config.cache_path, releases, self._config.usernames)


def _newest_page(client: Any, username: str) -> list[dict[str, Any]]:
    """The newest page of a user's collection listing, sorted by date added.

    Reaches past ``discogs_client``'s public surface, which models the listing
    without the sort parameters and would page through the whole collection to
    reach what this wants in one request. Confined to this one function so an
    upgrade that moves those privates breaks in a single place, with the
    request it was making written out beside it.
    """
    page: dict[str, Any] = client._get(
        f"{client._base_url}/users/{username}{_ADDITIONS_PAGE}"
    )
    return page.get("releases", [])


def load_or_fetch_collection(config: DiscogsConfig, token: str) -> AsPublished:
    """Return the collection's releases, preferring a fresh cache over a fetch.

    A fetch that fails falls back to the expired cache. The alternative is an
    appliance that a Discogs outage, an expired token, or a boot that beat the
    network stops entirely — while a perfectly serviceable day-old collection
    sits on disk.
    """
    cached = load_cache(config.cache_path, config.cache_ttl_hours, config.usernames)
    if cached is not None:
        return AsPublished(cached)

    try:
        releases = fetch_collection(config, token)
    except Exception as error:
        stale = load_cache(config.cache_path, float("inf"), config.usernames)
        if stale is None:
            raise
        journal.write(
            records.CollectionCacheStale(
                releases=len(stale),
                error=repr(error),
                traceback=traceback.format_exc(),
            )
        )
        return AsPublished(stale)
    save_cache(config.cache_path, releases, config.usernames)
    return AsPublished(releases)
