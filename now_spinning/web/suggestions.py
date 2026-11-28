from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ..clock import utc_now
from ..collection.release import Release, by_id
from ..config import Config
from ..history import History
from ..suggest import PlayedInWindow, Suggestion, by_hour, rank
from ..thread import to_thread
from .answers import answered, refused
from .install import Install


class SuggestionsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    after: int | None = None
    """The record that just played, which the others are ranked against."""
    tag: str | None = None
    """A genre or a style the record must have."""
    minutes: Annotated[int, Field(gt=0)] | None = None
    """How long the record may be. A record of unknown duration is left out."""
    this_hour: bool = False
    """Whether to rank by what is played at this time of day first."""


class SuggestionAnswer(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    cover_image: str | None
    tags: tuple[str, ...]
    """Its genres, then its styles."""
    duration_ms: int | None
    last_played_at: datetime | None
    shared: tuple[str, ...]
    """The tags it has in common with the record that just played."""
    held_back: bool
    """Whether it was suggested too recently to be put forward first."""


class SuggestionsAnswer(BaseModel):
    suggest: bool
    """Whether suggestions are on."""
    suggestions: tuple[SuggestionAnswer, ...]
    """Best first."""


def suggestion_routes(config: Config, install: Install) -> list[Route]:
    async def suggestions(request: Request) -> Response:
        try:
            query = SuggestionsQuery.model_validate(dict(request.query_params))
        except ValidationError:
            return refused(400, "those are no choices of a suggestion")
        if not config.suggest.enabled:
            return answered(SuggestionsAnswer(suggest=False, suggestions=()))
        read = await install.collection()
        ranked = await to_thread(
            _ranked,
            query,
            tuple(read.releases),
            await install.history() or History(),
            timedelta(days=config.suggest.min_repeat_interval_days),
        )
        return answered(
            SuggestionsAnswer(
                suggest=True,
                suggestions=tuple(_answer(one) for one in ranked[:_SUGGESTIONS]),
            )
        )

    return [Route("/api/suggestions", suggestions)]


_SUGGESTIONS = 10
"""In one answer."""


def _ranked(
    query: SuggestionsQuery,
    releases: tuple[Release, ...],
    history: History,
    repeat_after: timedelta,
) -> list[Suggestion]:
    at = utc_now()
    # Ranked before the rest are left out, so a tag weighs what it does in
    # the whole collection.
    ranked = rank(
        releases,
        history,
        just_played_release=None
        if query.after is None
        else by_id(releases, query.after),
        at=at,
        repeat_after=repeat_after,
        # So the record the panel suggested after this one's last side is not
        # held back as one suggested before.
        current_play=None
        if query.after is None
        else history.current_play(query.after, at),
    )
    chosen = [one for one in ranked if _fits(one.release, query)]
    return by_hour(chosen) if query.this_hour else chosen


def _fits(release: Release, query: SuggestionsQuery) -> bool:
    if query.tag is not None and query.tag not in release.tags:
        return False
    if query.minutes is None:
        return True
    duration_ms = release.duration_ms
    return duration_ms is not None and duration_ms <= query.minutes * 60_000


def _answer(suggestion: Suggestion) -> SuggestionAnswer:
    release, last_played = suggestion.release, suggestion.last_played
    return SuggestionAnswer(
        discogs_id=release.discogs_id,
        title=release.title,
        artist=release.artist,
        cover_image=release.cover_image,
        tags=release.tags,
        duration_ms=release.duration_ms,
        last_played_at=(
            last_played.at if isinstance(last_played, PlayedInWindow) else None
        ),
        shared=suggestion.shared,
        held_back=suggestion.held_back,
    )
