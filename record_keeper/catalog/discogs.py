"""Fetch, cache, and match against the user's Discogs collection.

On startup we page the collection, fetch each release's tracklist, and cache the
normalised result to a JSON file (refreshed on a configurable interval). We
match an ACR identification against every cached track by fuzzy
``artist + title`` similarity; the best above a threshold wins.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

from ..config import DiscogsConfig
from ..models import Identification, Release, Track
from .tracklist import build_tracks


def _normalise(text: str) -> str:
    return " ".join(text.lower().split())


def _ratio(na: str, nb: str) -> float:
    """Similarity of two already-normalised strings."""
    # SequenceMatcher scores two empty strings as a perfect 1.0; an empty ACR
    # field or untitled track must not produce a false match.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def similarity(a: str, b: str) -> float:
    return _ratio(_normalise(a), _normalise(b))


@dataclass(frozen=True)
class Match:
    release: Release
    track: Track
    score: float


def _release_from_dict(data: dict) -> Release:
    tracks = tuple(
        Track(
            position=t["position"],
            side=t["side"],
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


class Collection:
    """An in-memory, matchable view of cached releases."""

    def __init__(self, releases: list[Release]):
        self.releases = releases

    def match(self, ident: Identification, threshold: float) -> Match | None:
        """Find the best release/track for an ACR identification.

        Scores each track by the mean of artist similarity and title
        similarity, and returns the best one whose score clears ``threshold``.
        """
        # The ACR query is constant across the scan; normalise it once.
        artist_q = _normalise(ident.artist)
        title_q = _normalise(ident.title)
        best: Match | None = None
        for release in self.releases:
            artist_sim = _ratio(artist_q, _normalise(release.artist))
            for track in release.tracks:
                title_sim = _ratio(title_q, _normalise(track.title))
                score = (artist_sim + title_sim) / 2.0
                if best is None or score > best.score:
                    best = Match(release=release, track=track, score=score)
        if best is not None and best.score >= threshold:
            return best
        return None


def save_cache(path: Path, releases: list[Release]) -> None:
    payload = {
        "fetched_at": time.time(),
        "releases": [asdict(r) for r in releases],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_cache(path: Path, ttl_hours: float) -> list[Release] | None:
    """Return cached releases if the file exists and is within its TTL."""
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        age_hours = (time.time() - payload.get("fetched_at", 0)) / 3600.0
        if age_hours > ttl_hours:
            return None
        return [_release_from_dict(r) for r in payload.get("releases", [])]
    except (json.JSONDecodeError, OSError, KeyError, TypeError):
        # Unreadable or schema-mismatched cache: fall back to a live fetch.
        return None


def _primary_artist(discogs_release) -> str:
    artists = getattr(discogs_release, "artists", None) or []
    names = [getattr(a, "name", "") for a in artists]
    return ", ".join(n for n in names if n).strip()


def _cover_image(discogs_release) -> str | None:
    images = getattr(discogs_release, "images", None) or []
    for image in images:
        uri = image.get("uri") if isinstance(image, dict) else None
        if uri:
            return uri
    return None


def _raw_tracklist(discogs_release) -> list[dict]:
    """Pull the position/title/duration fields ``build_tracks`` consumes."""
    return [
        {
            "position": getattr(t, "position", ""),
            "title": getattr(t, "title", ""),
            "duration": getattr(t, "duration", ""),
        }
        for t in (getattr(discogs_release, "tracklist", None) or [])
    ]


def _normalise_release(discogs_release) -> Release:
    """Convert one ``discogs_client`` release to our :class:`Release`."""
    return Release(
        discogs_id=discogs_release.id,
        title=getattr(discogs_release, "title", ""),
        artist=_primary_artist(discogs_release),
        tracks=build_tracks(_raw_tracklist(discogs_release)),
        cover_image=_cover_image(discogs_release),
    )


def fetch_collection(config: DiscogsConfig, token: str) -> list[Release]:
    """Page the user's Discogs collection and normalise each release.

    Uses ``python3-discogs-client``; its built-in throttling respects the
    60 req/min cap. Imported lazily so tests and the cache path don't need the
    dependency installed.
    """
    import discogs_client

    client = discogs_client.Client(config.user_agent, user_token=token)
    identity = client.identity()
    user = client.user(config.username) if config.username else identity

    folder = user.collection_folders[0]
    return [_normalise_release(item.release) for item in folder.releases]


def load_or_fetch_collection(config: DiscogsConfig, token: str) -> Collection:
    """Return a :class:`Collection`, preferring a fresh cache over a live fetch."""
    cached = load_cache(config.cache_path, config.cache_ttl_hours)
    if cached is not None:
        return Collection(cached)

    releases = fetch_collection(config, token)
    save_cache(config.cache_path, releases)
    return Collection(releases)
