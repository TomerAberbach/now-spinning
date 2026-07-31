"""Fetch, cache, and match against the configured Discogs collections.

On startup we page each collection, fetch each release's tracklist, and cache the
normalized result to a JSON file (refreshed on a configurable interval). We
match an ACR identification against every cached track by fuzzy
``artist + title`` similarity; the best above a threshold wins.
"""

from __future__ import annotations

import json
import re
import time
import traceback
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, cast

from .. import journal
from ..config import DiscogsConfig
from ..journal import records
from ..models import Identification, Release, Track
from .cachefile import write_json
from .tracklist import build_tracks


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _ratio(na: str, nb: str) -> float:
    """Similarity of two already-normalized strings."""
    # SequenceMatcher scores two empty strings as a perfect 1.0; an empty ACR
    # field or untitled track must not produce a false match.
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def similarity(a: str, b: str) -> float:
    return _ratio(_normalize(a), _normalize(b))


_WORD_RE = re.compile(r"[^\W_]+")


def _artist_similarity(na: str, nb: str) -> float:
    """Artist similarity of two already-normalized strings.

    ACR credits every featured artist while a Discogs release usually
    credits only the primary, so one string is often a word-level superset
    of the other ("Abhi The Nomad" vs "Abhi The Nomad, Harrison Sands, …").
    Edit distance punishes supersets; whole-word containment is a full match.
    """
    ta, tb = _WORD_RE.findall(na), _WORD_RE.findall(nb)
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if short and any(
        long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1)
    ):
        return 1.0
    return _ratio(na, nb)


# A trailing qualifier like "(Intro)" / "(Reprise)" / "(Live)"; never a
# leading one ("(Don't Fear) The Reaper" must stay intact).
_TRAILING_PARENTHETICAL_RE = re.compile(r"\s*\([^)]*\)\s*$")


_PARENTHETICAL_RE = re.compile(r"\(([^)]*)\)")
_SOURCE_WORK_RE = re.compile(
    r"^from\s+(?:the\s+(?:film|movie|motion picture)\s+)?(.+)$"
)
_QUOTES = "\"'“”‘’«»"


def _title_queries(nq: str) -> tuple[str, ...]:
    """A normalized query title, plus any work it credits as its source.

    ACR names a cue and credits the work it comes from ("One Summer's Day
    (Japanese Version / from 'Spirited Away')"), while a soundtrack
    compilation lists the work itself as the track. Only a credit inside a
    qualifier counts, so an ordinary "from" in a title stays part of it.
    """
    queries = [nq]
    for qualifier in _PARENTHETICAL_RE.findall(nq):
        for part in re.split(r"[/;,]", qualifier):
            credit = _SOURCE_WORK_RE.match(part.strip())
            if credit:
                work = credit.group(1).strip(_QUOTES + " ")
                if work:
                    queries.append(work)
    return tuple(queries)


def _title_similarity(queries: tuple[str, ...], title: str) -> float:
    """Similarity of a query's title candidates to a track title.

    A trailing parenthetical variant ("Song (Intro)") also scores against its
    base title; ACR's metadata often omits the qualifier even when it matched
    the variant recording.
    """
    title_n = _normalize(title)
    candidates = [title_n]
    stripped = _normalize(_TRAILING_PARENTHETICAL_RE.sub("", title))
    if stripped and stripped != title_n:
        candidates.append(stripped)
    return max(_ratio(q, c) for q in queries for c in candidates)


@dataclass(frozen=True)
class Match:
    release: Release
    track: Track
    score: float


def _release_from_dict(data: dict[str, Any]) -> Release:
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

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: tuple[int, int] | None = None,
    ) -> Match | None:
        """Find the best release/track for an ACR identification.

        Scores each track by the mean of artist similarity and title
        similarity, and returns the best one whose score clears ``threshold``.

        A trailing parenthetical variant ("Song (Intro)") ties its base
        title; ACR's metadata often omits the qualifier even when it matched
        the variant recording. A work the query credits as its source ("…
        (from 'Spirited Away')") scores as a title of its own, for the
        soundtrack compilation that lists the work as the track. Ties break
        by how close each track's Discogs duration is to ACR's recording
        duration; then agreement with
        ``prefer``, the current tracking context as ``(discogs_id,
        track_index)`` (an ambiguous fingerprint defers to where the playhead
        says we are); then the earliest tracklist position (short variants
        precede their full siblings, and sessions usually start at a side's
        top). The next identification self-corrects a wrong tie-break.
        """
        # The ACR query is constant across the scan; normalize it once.
        artist_q = _normalize(ident.artist)
        title_qs = _title_queries(_normalize(ident.title))
        scored: list[Match] = []  # tracklist order, the tie fallback
        for release in self.releases:
            artist_sim = _artist_similarity(artist_q, _normalize(release.artist))
            for track in release.tracks:
                score = (artist_sim + _title_similarity(title_qs, track.title)) / 2.0
                scored.append(Match(release=release, track=track, score=score))
        if not scored:
            return None
        best_score = max(m.score for m in scored)
        if best_score < threshold:
            return None
        contenders = [m for m in scored if m.score >= best_score - 1e-6]
        return _break_tie(contenders, ident, prefer)


def _break_tie(
    contenders: list[Match],
    ident: Identification,
    prefer: tuple[int, int] | None,
) -> Match:
    """Pick among equal-scored matches: duration proximity, then the caller's
    tracking context, then the earliest tracklist position."""
    duration_ms = ident.duration_ms
    if duration_ms:
        timed = [
            (m, m.track.duration_ms)
            for m in contenders
            if m.track.duration_ms is not None
        ]
        if timed:
            return min(timed, key=lambda pair: abs(pair[1] - duration_ms))[0]
    if prefer is not None:
        for m in contenders:
            if (m.release.discogs_id, m.track.index) == prefer:
                return m
    return contenders[0]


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
    sides, often no durations) that starve the timing model.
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
        # The client models the collection listing without the sort
        # parameters, and its pagination would fetch every page; this needs
        # one specific page.
        page = client._get(f"{client._base_url}/users/{user.username}{_ADDITIONS_PAGE}")
        listed: list[dict[str, Any]] = page.get("releases", [])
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


def load_or_fetch_collection(config: DiscogsConfig, token: str) -> Collection:
    """Return a :class:`Collection`, preferring a fresh cache over a live fetch.

    A fetch that fails falls back to the expired cache. The alternative is an
    appliance that a Discogs outage, an expired token, or a boot that beat the
    network takes off the air entirely — while a perfectly serviceable
    day-old collection sits on disk.
    """
    cached = load_cache(config.cache_path, config.cache_ttl_hours, config.usernames)
    if cached is not None:
        return Collection(cached)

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
        return Collection(stale)
    save_cache(config.cache_path, releases, config.usernames)
    return Collection(releases)
