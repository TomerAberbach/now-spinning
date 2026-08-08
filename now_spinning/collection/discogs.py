"""Fetch and cache the configured Discogs collections.

On startup we page each collection, fetch each release's tracklist, and cache
the normalized result to a JSON file (re-fetched on a configurable interval).
Everything Discogs-shaped lives here — its API, its disambiguation suffixes,
its format entries — and matching against what comes back does not.

The API is called directly over ``httpx2`` rather than through
``python3-discogs-client``, because that client is synchronous: a pass over
the collection is a request per release, and every one of them stopped the
analysis loop or occupied a thread for as long as Discogs took to answer.
The contract used here is four GETs and a page cursor.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import traceback
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx2

from .. import journal
from ..config import DiscogsConfig
from ..files import write_json
from ..http import OwnedClient
from ..journal import entries
from .release import Company, Credit, Release, Track
from .source import ReleaseSource
from .tracklist import build_tracks

# What the cache holds. Moved when a field is added that a session would
# otherwise go without until the TTL expired, which for the metadata behind a
# fact is a day of saying nothing it could have said.
_CACHE_VERSION = 2


def _credits_from_dicts(listed: Any) -> tuple[Credit, ...]:
    return tuple(
        Credit(name=c["name"], role=c["role"], uncredited=c.get("uncredited", False))
        for c in _listed(listed)
    )


def _release_from_dict(data: dict[str, Any]) -> Release:
    tracks = tuple(
        Track(
            position=t["position"],
            index=t["index"],
            title=t["title"],
            duration_ms=t["duration_ms"],
            artists=tuple(t.get("artists") or ()),
            credits=_credits_from_dicts(t.get("credits")),
        )
        for t in data["tracks"]
    )
    return Release(
        discogs_id=data["discogs_id"],
        title=data["title"],
        artist=data["artist"],
        tracks=tracks,
        cover_image=data.get("cover_image"),
        genres=tuple(data.get("genres") or ()),
        styles=tuple(data.get("styles") or ()),
        date_added=data.get("date_added"),
        rating=data.get("rating"),
        year=data.get("year"),
        original_year=data.get("original_year"),
        country=data.get("country"),
        companies=tuple(
            Company(discogs_id=c["discogs_id"], name=c["name"], role=c["role"])
            for c in _listed(data.get("companies"))
        ),
        credits=_credits_from_dicts(data.get("credits")),
    )


def save_cache(path: Path, releases: list[Release], usernames: list[str]) -> None:
    """Persist the fetched collection, best effort.

    The cache only saves the next startup a fetch, so a filesystem that won't
    take it (a read-only SD card, a full one) costs nothing this session and
    must not cost the session itself.
    """
    payload = {
        "version": _CACHE_VERSION,
        "fetched_at": time.time(),
        "usernames": usernames,
        "releases": [asdict(r) for r in releases],
    }
    try:
        write_json(path, payload)
    except OSError as error:
        journal.write(
            entries.CollectionCacheUnwritable(
                path=str(path), error=repr(error), traceback=traceback.format_exc()
            )
        )


def read_cache(path: Path) -> list[Release]:
    """Every release a cache file holds, whatever its age.

    For the offline scripts, which want the shelf a session would have and
    have no session to ask. A journal's ``from_entry`` will not do: it reads
    the shape a journal records a release in, which is a subset, and the
    fields it leaves out are silently absent rather than an error.
    """
    payload: Any = json.loads(path.read_text(encoding="utf-8"))
    listed: Any = (
        cast("dict[str, Any]", payload).get("releases", payload)
        if isinstance(payload, dict)
        else payload
    )
    return [_release_from_dict(_fields(r)) for r in _listed(listed)]


def load_cache(
    path: Path, ttl_hours: float, usernames: list[str]
) -> list[Release] | None:
    """Return cached releases if the file exists, is within its TTL, was
    fetched for the same set of collections (a usernames edit takes effect
    immediately instead of waiting out the TTL), and holds the fields this
    version reads."""
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        age_hours = (time.time() - payload.get("fetched_at", 0)) / 3600.0
        if age_hours > ttl_hours:
            return None
        if payload.get("usernames", []) != usernames:
            return None
        if payload.get("version") != _CACHE_VERSION:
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


def _listed(value: Any) -> list[Any]:
    """A JSON array as one; anything else as empty."""
    return cast("list[Any]", value) if isinstance(value, list) else []


class UnexpectedPayload(ValueError):
    """Discogs answered with a document this cannot read.

    Raised where a lenient reading would produce a plausible answer instead of
    no answer: a listing that is not a list of releases, or a listed release
    with no ID, both read leniently as a collection of nothing. That empty
    collection is then saved over the cache and swapped in as a successful
    pass, and every record goes unidentified until Discogs answers normally
    again — twice over, because the next startup loads the emptied cache.
    """


def _required_listing(value: Any, field: str) -> list[Any]:
    """A JSON array as one; anything else as an error naming the field."""
    if not isinstance(value, list):
        raise UnexpectedPayload(f"{field} is {type(value).__name__}, not a list")
    return cast("list[Any]", value)


def _primary_artist(release: dict[str, Any]) -> str:
    names = (_fields(a).get("name") or "" for a in _listed(release.get("artists")))
    return _normalize_artist(", ".join(n for n in names if n))


def _cover_image(release: dict[str, Any]) -> str | None:
    for image in _listed(release.get("images")):
        uri = _fields(image).get("uri")
        if uri:
            return cast("str", uri)
    return None


def _track_artists(track: dict[str, Any]) -> list[str]:
    """Who Discogs credits a track to, where it credits the track at all.

    Present on the records whose release credit misleads — a soundtrack, a
    compilation — and absent on a record by one artist, where the release
    credit is already right.
    """
    names = (_fields(a).get("name") or "" for a in _listed(track.get("artists")))
    return [_normalize_artist(name) for name in names if name]


def _raw_tracklist(release: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull the fields ``build_tracks`` consumes."""
    return [
        {
            "position": _fields(t).get("position", ""),
            "title": _fields(t).get("title", ""),
            "duration": _fields(t).get("duration", ""),
            "credits": _credits(_fields(t).get("extraartists")),
            "artists": _track_artists(_fields(t)),
        }
        for t in _listed(release.get("tracklist"))
    ]


def _formats_are_vinyl(formats: Any) -> bool:
    """True when any of the listed formats is Vinyl.

    Collections mix formats (CD + LP of the same album); only vinyl can be
    on the turntable, and a CD entry brings digital-style tracklists (no
    sides, often no durations) that leave the timing model without what it
    depends on.
    """
    return any(_fields(f).get("name") == "Vinyl" for f in _listed(formats))


def _names(value: Any) -> tuple[str, ...]:
    """The strings of a JSON array of them, in order, without the blanks."""
    stripped = (item.strip() for item in _listed(value) if isinstance(item, str))
    return tuple(item for item in stripped if item)


def _added_at(item: dict[str, Any]) -> str | None:
    """When a listed record entered the collection, in UTC.

    Discogs answers in the offset the owner was in when they added it, so a
    record added abroad sorts among the ones added at home unless every
    moment is converted to one zone first.
    """
    added = item.get("date_added")
    if not isinstance(added, str):
        return None
    try:
        return datetime.fromisoformat(added).astimezone(UTC).isoformat()
    except ValueError:
        return None


def _rating(item: dict[str, Any]) -> int | None:
    """What the owner rated a listed record, where they rated it.

    Discogs answers 0 for a record nobody rated, which is a number that
    ranks below every real rating rather than beside them.
    """
    rating = item.get("rating")
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        return None
    return rating


# A bracketed qualifier on a Discogs role: "Organ [Uncredited]", "Bass
# [Electric]". The one worth reading is the first, which marks a musician the
# sleeve does not name.
_ROLE_QUALIFIER_RE = re.compile(r"\s*\[([^\]]*)\]")


def _credits(value: Any) -> tuple[Credit, ...]:
    """The people a release or a track credits, one entry per role.

    Discogs joins several roles for one person with commas ("Bass, Vocals"),
    so they are split apart: a question about who played bass should not have
    to scan a string for it.
    """
    found: list[Credit] = []
    for entry in _listed(value):
        fields = _fields(entry)
        # The same-name suffix is Discogs bookkeeping, and a fact naming
        # "Mick Jones (2)" puts it on a panel someone reads.
        name = _normalize_artist((fields.get("name") or "").strip())
        roles = fields.get("role")
        if not name or not isinstance(roles, str):
            continue
        for role in roles.split(","):
            uncredited = "uncredited" in role.lower()
            bare = _ROLE_QUALIFIER_RE.sub("", role).strip()
            if bare:
                found.append(Credit(name=name, role=bare, uncredited=uncredited))
    return tuple(found)


def _companies(value: Any) -> tuple[Company, ...]:
    """The businesses a release names, and what each of them did."""
    found: list[Company] = []
    for entry in _listed(value):
        fields = _fields(entry)
        company_id = fields.get("id")
        name = (fields.get("name") or "").strip()
        role = (fields.get("entity_type_name") or "").strip()
        if isinstance(company_id, int) and name and role:
            found.append(Company(discogs_id=company_id, name=name, role=role))
    return tuple(found)


def _year(value: Any) -> int | None:
    """A Discogs year, where it is one. Zero is how it says it has none."""
    return value if isinstance(value, int) and value > 0 else None


def _country(release: dict[str, Any]) -> str | None:
    country = release.get("country")
    return country.strip() or None if isinstance(country, str) else None


def _normalize_release(
    release: dict[str, Any],
    listed: dict[str, Any],
    master: dict[str, Any] | None = None,
) -> Release:
    """Convert one Discogs release document to our :class:`Release`.

    What the collection knows about the record comes from ``listed``, the
    entry that named it: the release document is the pressing, and when it
    was shelved and what its owner made of it are not properties of one.

    ``master`` is the master release Discogs groups every pressing of the
    recording under, which is the only place its own year is. Optional
    because a release may belong to no master, and because the year is worth
    one request rather than a fetch that fails without it.
    """
    original = _year((master or {}).get("year"))
    pressed = _year(release.get("year"))
    return Release(
        discogs_id=release["id"],
        title=release.get("title") or "",
        artist=_primary_artist(release),
        tracks=build_tracks(_raw_tracklist(release)),
        cover_image=_cover_image(release),
        genres=_names(release.get("genres")),
        styles=_names(release.get("styles")),
        date_added=_added_at(listed),
        rating=_rating(listed),
        year=pressed,
        # Held only where it says something the pressing year does not: a
        # master dated the same year as the pressing in front of it is the
        # original, and "recorded in 1977, pressed in 1977" is not a fact.
        original_year=original if original != pressed else None,
        country=_country(release),
        companies=_companies(release.get("companies")),
        credits=_credits(release.get("extraartists")),
    )


_BASE_URL = "https://api.discogs.com"

# The status Discogs turns a request away with once the window is full.
_TOO_MANY_REQUESTS = 429


@dataclass(frozen=True)
class RateLimit:
    """How a pass paces itself against Discogs's cap, and what it does when it
    is turned away anyway.

    Every one of these is a wait a pass sits out or a count it works against,
    so a caller driving one has to be able to say something shorter: settings
    read off an object the pass was handed, rather than module constants
    resolved wherever they happen to be read.
    """

    # Discogs allows 60 requests a minute against a token, measured over a
    # sliding window, and answers 429 past it. Spacing requests evenly holds a
    # pass under the cap without ever having to be turned away and wait a
    # minute for the window to clear.
    min_request_interval_s: float = 1.0
    # How many times a refused request waits and asks again before the pass
    # gives up. A rate limit clears in under a minute, so anything still
    # refusing after two waits is not a rate limit, and the pass runs again on
    # the TTL.
    max_waits: int = 2
    # What to wait when a 429 arrives anyway and carries no Retry-After.
    default_retry_after_s: float = 60.0


# One listing page is 100 items, the most Discogs serves at once.
_PER_PAGE = 100


class _Api:
    """The Discogs HTTP API: authenticated GETs, evenly spaced.

    One at a time, because the rate limit is per token rather than per
    connection, so requests in flight together only arrive at the cap sooner.
    """

    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._rate_limit = rate_limit or RateLimit()
        # The token goes in a header rather than the query string Discogs also
        # accepts, so nothing logging a URL logs the credential with it. The
        # user agent Discogs also insists on rides on the client, since every
        # service wants one and none of them wants a different one.
        self._headers = {"Authorization": f"Discogs token={token}"}
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)
        self._next_request_at = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def identity(self) -> str:
        """The username the token belongs to."""
        return cast("str", (await self.get("/oauth/identity"))["username"])

    async def master(self, master_id: int) -> dict[str, Any]:
        return await self.get(f"/masters/{master_id}")

    async def release(self, release_id: int) -> dict[str, Any]:
        """One release, with its tracklist."""
        return await self.get(f"/releases/{release_id}")

    async def collection_page(
        self, username: str, *, page: int, newest_first: bool
    ) -> dict[str, Any]:
        """One page of a user's collection listing.

        Sorted newest-first for a targeted pass, so every addition since the
        last one is on the first page.
        """
        params: dict[str, str | int] = {"per_page": _PER_PAGE, "page": page}
        if newest_first:
            params |= {"sort": "added", "sort_order": "desc"}
        return await self.get(
            f"/users/{username}/collection/folders/0/releases", params=params
        )

    async def get(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> dict[str, Any]:
        """The JSON document at ``path``, waiting out a rate limit if asked to.

        The last refusal is raised rather than waited out, because there is no
        request left for the wait to buy a slot for.
        """
        waits = 0
        while True:
            await self._wait_for_a_slot()
            response = await self._http.client.get(
                f"{_BASE_URL}{path}", params=params, headers=self._headers
            )
            if (
                response.status_code == _TOO_MANY_REQUESTS
                and waits < self._rate_limit.max_waits
            ):
                waits += 1
                await asyncio.sleep(self._retry_after_s(response))
                continue
            response.raise_for_status()
            return _fields(response.json())

    async def _wait_for_a_slot(self) -> None:
        now = time.monotonic()
        if now < self._next_request_at:
            await asyncio.sleep(self._next_request_at - now)
        self._next_request_at = (
            time.monotonic() + self._rate_limit.min_request_interval_s
        )

    def _retry_after_s(self, response: httpx2.Response) -> float:
        default = self._rate_limit.default_retry_after_s
        header = response.headers.get("Retry-After")
        try:
            return float(header) if header else default
        except ValueError:
            # Retry-After may also be a date, which is worth no parser here.
            return default


@asynccontextmanager
async def _api(
    config: DiscogsConfig,
    token: str,
    client: httpx2.AsyncClient | None,
    rate_limit: RateLimit | None = None,
) -> AsyncGenerator[_Api]:
    """An API open for the length of one pass.

    A pass runs once a day, or once an hour at its most frequent, so a
    connection pool held between them would spend nearly all its life idle.
    Within a pass the connection is reused across every request.
    """
    api = _Api(config, token, client=client, rate_limit=rate_limit)
    try:
        yield api
    finally:
        await api.aclose()


async def _usernames(api: _Api, config: DiscogsConfig) -> list[str]:
    """The collections to merge: those configured, or the token's own.

    A household can have one collection per person, and a release owned by
    more than one of them is kept once.
    """
    return config.usernames or [await api.identity()]


async def _release_if_new(
    api: _Api, item: dict[str, Any], seen: set[int]
) -> Release | None:
    """Fetch and normalize one listed release, or skip it.

    Skipped when it has been seen or isn't vinyl. The format comes from the
    listing entry, so a CD costs nothing: the tracklist a release is wanted
    for is the request, and the listing carries no tracklist.
    """
    info = _fields(item.get("basic_information"))
    release_id = info.get("id")
    if not isinstance(release_id, int):
        raise UnexpectedPayload("a listed release has no ID")
    if release_id in seen:
        return None
    if not _formats_are_vinyl(info.get("formats")):
        return None
    seen.add(release_id)
    release = await api.release(release_id)
    return _normalize_release(release, item, await _master(api, release))


async def _master(api: _Api, release: dict[str, Any]) -> dict[str, Any] | None:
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


async def _every_page(api: _Api, username: str) -> AsyncIterator[dict[str, Any]]:
    """Every item of a user's collection, a page at a time."""
    page = 1
    while True:
        payload = await api.collection_page(username, page=page, newest_first=False)
        for item in _required_listing(payload.get("releases"), "the collection page"):
            yield _fields(item)
        pages = _fields(payload.get("pagination")).get("pages") or 1
        if page >= int(pages):
            return
        page += 1


async def _newest_page(api: _Api, username: str) -> list[dict[str, Any]]:
    """The newest page of a user's collection, sorted by when it was added."""
    payload = await api.collection_page(username, page=1, newest_first=True)
    listing = _required_listing(payload.get("releases"), "the collection page")
    return [_fields(item) for item in listing]


async def fetch_collection(
    config: DiscogsConfig,
    token: str,
    *,
    client: httpx2.AsyncClient | None = None,
    rate_limit: RateLimit | None = None,
) -> list[Release]:
    """Page each configured Discogs collection and normalize every release."""
    async with _api(config, token, client, rate_limit) as api:
        releases: list[Release] = []
        seen: set[int] = set()
        for username in await _usernames(api, config):
            async for item in _every_page(api, username):
                release = await _release_if_new(api, item, seen)
                if release is not None:
                    releases.append(release)
        return releases


async def fetch_new_releases(
    config: DiscogsConfig,
    token: str,
    known_ids: set[int],
    *,
    client: httpx2.AsyncClient | None = None,
    rate_limit: RateLimit | None = None,
) -> list[Release]:
    """Normalize the collection's newest additions that aren't already known.

    A full fetch costs one request per release, which answers "did anything
    change anywhere" but takes a minute to answer "is the record on the
    turntable one I just bought". Sorting newest-first puts every addition on
    the first page, so this costs one listing request per collection plus one
    per genuinely-new record — an answer while the first track is still
    playing.
    """
    async with _api(config, token, client, rate_limit) as api:
        releases: list[Release] = []
        seen = set(known_ids)
        for username in await _usernames(api, config):
            for item in await _newest_page(api, username):
                release = await _release_if_new(api, item, seen)
                if release is not None:
                    releases.append(release)
        return releases


class AsPublished(tuple[Release, ...]):
    """Releases exactly as Discogs published them, before anything overlays them.

    A type of its own because a report on what the observed durations and the
    published ones disagree about is worthless run against a tracklist the
    observed ones have already filled in: it would find agreement everywhere
    and say the collection needs no fixing. Only a fetch produces one, so the
    overlaid view cannot be passed by mistake.
    """


class DiscogsSource(ReleaseSource):
    """The Discogs collection as somewhere to fetch releases from and keep them.

    One object rather than three functions each taking the same credentials,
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

    async def fetch_all(self) -> list[Release]:
        return await fetch_collection(
            self._config,
            self._token,
            client=self._client,
            rate_limit=self._rate_limit,
        )

    async def fetch_added(self, known_ids: set[int]) -> list[Release]:
        return await fetch_new_releases(
            self._config,
            self._token,
            known_ids,
            client=self._client,
            rate_limit=self._rate_limit,
        )

    def save(self, releases: list[Release]) -> None:
        save_cache(self._config.cache_path, releases, self._config.usernames)


async def load_or_fetch_collection(
    config: DiscogsConfig,
    token: str,
    *,
    client: httpx2.AsyncClient | None = None,
    rate_limit: RateLimit | None = None,
) -> AsPublished:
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
        releases = await fetch_collection(
            config, token, client=client, rate_limit=rate_limit
        )
    except Exception as error:
        stale = load_cache(config.cache_path, float("inf"), config.usernames)
        if stale is None:
            raise
        journal.write(
            entries.CollectionCacheStale(
                releases=len(stale),
                error=repr(error),
                traceback=traceback.format_exc(),
            )
        )
        return AsPublished(stale)
    save_cache(config.cache_path, releases, config.usernames)
    return AsPublished(releases)
