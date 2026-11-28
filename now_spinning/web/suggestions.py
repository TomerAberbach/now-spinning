from __future__ import annotations

from collections import Counter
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
    """How long the record may be."""
    side_minutes: Annotated[int, Field(gt=0)] | None = None
    """How long one of its sides may be."""
    unknown: bool = False
    """Whether a record of unknown duration fits any time."""
    this_hour: bool = False
    """Whether to rank by what is played at this time of day first."""


class SideDuration(BaseModel):
    side: str
    duration_ms: int


class SuggestionAnswer(BaseModel):
    discogs_id: int
    title: str
    artist: str | None
    cover_image: str | None
    tags: tuple[str, ...]
    """Its genres, then its styles."""
    duration_ms: int | None
    fitting_side: SideDuration | None
    """The longest of its sides that fits the time asked for. None where none
    was asked for, or none is known to."""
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
    tags: tuple[str, ...]
    """Every record's, the one on the most records first."""
    unknown: int
    """How many more would fit, were their durations known."""


def suggestion_routes(config: Config, install: Install) -> list[Route]:
    async def suggestions(request: Request) -> Response:
        try:
            query = SuggestionsQuery.model_validate(dict(request.query_params))
        except ValidationError:
            return refused(400, "those are no choices of a suggestion")
        if not config.suggest.enabled:
            return answered(
                SuggestionsAnswer(suggest=False, suggestions=(), tags=(), unknown=0)
            )
        read = await install.collection()
        answer = await to_thread(
            _suggestions,
            query,
            tuple(read.releases),
            await install.history() or History(),
            timedelta(days=config.suggest.min_repeat_interval_days),
        )
        return answered(answer)

    return [Route("/suggestions", suggestions)]


_SUGGESTIONS = 10
"""In one answer."""


def _suggestions(
    query: SuggestionsQuery,
    releases: tuple[Release, ...],
    history: History,
    repeat_after: timedelta,
) -> SuggestionsAnswer:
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
        current_play=None if query.after is None else history.last_play(query.after),
    )
    tagged = [
        one for one in ranked if query.tag is None or query.tag in one.release.tags
    ]
    fits = [(one, _fits(one.release, query)) for one in tagged]
    chosen = [one for one, fit in fits if fit or (fit is None and query.unknown)]
    ordered = by_hour(chosen) if query.this_hour else chosen
    return SuggestionsAnswer(
        suggest=True,
        suggestions=tuple(
            _answer(one, query.side_minutes) for one in ordered[:_SUGGESTIONS]
        ),
        tags=_tags(releases),
        unknown=0 if query.unknown else sum(fit is None for _, fit in fits),
    )


def _tags(releases: tuple[Release, ...]) -> tuple[str, ...]:
    counts = Counter(tag for release in releases for tag in release.tags)
    return tuple(sorted(counts, key=lambda tag: (-counts[tag], tag.casefold())))


def _fits(release: Release, query: SuggestionsQuery) -> bool | None:
    """Whether the record fits the time there is, and None where its durations
    leave that unknown."""
    whole = (
        True if query.minutes is None else _within(release.duration_ms, query.minutes)
    )
    side = (
        True
        if query.side_minutes is None
        else _any_within(
            [release.side_duration_ms(side) for side in release.sides],
            query.side_minutes,
        )
    )
    if whole is False or side is False:
        return False
    return None if whole is None or side is None else True


def _within(duration_ms: int | None, minutes: int) -> bool | None:
    return None if duration_ms is None else duration_ms <= minutes * 60_000


def _any_within(durations_ms: list[int | None], minutes: int) -> bool | None:
    fits = [_within(duration_ms, minutes) for duration_ms in durations_ms]
    if True in fits:
        return True
    return None if None in fits or not fits else False


def _answer(suggestion: Suggestion, side_minutes: int | None) -> SuggestionAnswer:
    release, last_played = suggestion.release, suggestion.last_played
    return SuggestionAnswer(
        discogs_id=release.discogs_id,
        title=release.title,
        artist=release.artist,
        cover_image=release.cover_image,
        tags=release.tags,
        duration_ms=release.duration_ms,
        fitting_side=_fitting_side(release, side_minutes),
        last_played_at=(
            last_played.at if isinstance(last_played, PlayedInWindow) else None
        ),
        shared=suggestion.shared,
        held_back=suggestion.held_back,
    )


def _fitting_side(release: Release, minutes: int | None) -> SideDuration | None:
    if minutes is None:
        return None
    sides = [
        SideDuration(side=side, duration_ms=duration_ms)
        for side in release.sides
        if (duration_ms := release.side_duration_ms(side)) is not None
        and _within(duration_ms, minutes)
    ]
    return max(sides, key=lambda side: side.duration_ms, default=None)
