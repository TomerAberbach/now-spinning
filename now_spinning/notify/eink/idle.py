"""The idle rotation: what the panel shows between records, built from the
listening history."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from enum import StrEnum

from ...clock import utc_now
from ...collection.collection import Collection
from ...collection.places import Place, PlaceLocator
from ...collection.release import PRESSED_BY, Company, Release, VinylFormat
from ...history import History, HistoryReader
from ...history.lines import ListenLine, PlaybackLine
from ...thread import to_thread
from ...units import Units
from .cities import city_as_far
from .groove import groove_traced
from .screen import (
    BlankScreen,
    DistanceScreen,
    Drawable,
    ListeningScreen,
    Origin,
    OriginsScreen,
    Stage,
    is_end_of_record,
    is_idle,
)


class IdleSlot(StrEnum):
    LISTENING = "listening"
    DISTANCE = "distance"
    ORIGINS = "origins"


ROTATION = (IdleSlot.LISTENING, IdleSlot.DISTANCE, IdleSlot.ORIGINS)


def slots_after(showing: Drawable | None) -> tuple[IdleSlot, ...]:
    """The slots to try for the screen after ``showing``, in order. An idle
    screen's own slot comes last, so a rotation with nothing else to show
    draws it afresh."""
    match showing:
        case ListeningScreen():
            slot = IdleSlot.LISTENING
        case DistanceScreen():
            slot = IdleSlot.DISTANCE
        case OriginsScreen():
            slot = IdleSlot.ORIGINS
        case _:
            return ROTATION
    at = ROTATION.index(slot)
    return ROTATION[at + 1 :] + ROTATION[: at + 1]


class IdleScreens:
    """Builds the rotation's screens. The history is read and the screens are
    built on a thread, and the collection is read on the loop. A company not
    yet placed is looked up on a task of its own, so a screen is built from
    the places already known and the lookups show at the next move."""

    def __init__(
        self,
        *,
        history_reader: HistoryReader | None = None,
        collection: Collection | None = None,
        locator: PlaceLocator | None = None,
        home: Place | None = None,
        units: Units = Units.IMPERIAL,
        wall_clock: Callable[[], datetime] = utc_now,
        zone: tzinfo | None = None,
    ):
        """``collection`` gives each side its size and speed and each record
        the companies that made it, ``locator`` places the companies, and
        ``home`` is what the distance is compared with and is marked on the
        map of where a record was made. ``units`` writes the distance."""
        self._history_reader = history_reader
        self._collection = collection
        self._locator = locator
        self._home = home
        self._units = units
        self._lookups: asyncio.Task[object] | None = None
        self._wall_clock = wall_clock
        self._zone = zone

    @property
    def rotates(self) -> bool:
        """Whether there is a history to build the rotation from."""
        return self._history_reader is not None

    async def next_screen(self, showing: Drawable | None) -> Drawable:
        """Where no slot has anything to show, an end of record is drawn again
        and anything else gives way to a blank. The collection is read on the
        loop, because it builds the view it answers with as it is read."""
        if self._history_reader is not None:
            releases = () if self._collection is None else self._collection.releases
            history = await to_thread(self._history_reader.read)
            now = self._wall_clock()
            for slot in slots_after(showing):
                screen = await self._screen(slot, history, releases, now)
                if screen is not None:
                    return screen
        if showing is not None and (is_end_of_record(showing) or is_idle(showing)):
            return showing
        return BlankScreen()

    def night_left(self, *, start_hour: int, end_hour: int) -> timedelta | None:
        """How long the night now falls in has left to run, on the rotation's
        own clock, or None outside it."""
        return night_left(
            self._wall_clock(), self._zone, start_hour=start_hour, end_hour=end_hour
        )

    async def _screen(
        self,
        slot: IdleSlot,
        history: History,
        releases: Sequence[Release],
        now: datetime,
    ) -> Drawable | None:
        match slot:
            case IdleSlot.LISTENING:
                return await to_thread(listening_screen, history, now, self._zone)
            case IdleSlot.DISTANCE:
                return await to_thread(
                    distance_screen,
                    history,
                    releases,
                    self._home,
                    now,
                    self._zone,
                    units=self._units,
                )
            case IdleSlot.ORIGINS:
                return self._origins(history, releases)

    def _origins(
        self, history: History, releases: Sequence[Release]
    ) -> OriginsScreen | None:
        """The most recently played record with a place known for a stage of
        its making. Every company the recent records name is looked up in the
        meantime."""
        if self._locator is None:
            return None
        recent = recently_played(history, releases, count=_RECENT_RECORDS)
        self._look_up(
            company for release in recent for company in making_companies(release)
        )
        for release in recent:
            known = self._locator.known(making_companies(release))
            if (screen := origins_screen(release, known, self._home)) is not None:
                return screen
        return None

    def _look_up(self, companies: Iterable[Company]) -> None:
        """Once at a time, and for as long as the lookups take, because
        nothing waits on them. The locator skips a company already asked
        about."""
        if self._locator is None or (
            self._lookups is not None and not self._lookups.done()
        ):
            return
        self._lookups = asyncio.create_task(
            self._locator.places(list(companies), bounded=False), name="idle-places"
        )

    async def aclose(self) -> None:
        if (lookups := self._lookups) is not None:
            lookups.cancel()
            await asyncio.gather(lookups, return_exceptions=True)


_WEEK_DAYS = 7


def listening_screen(
    history: History, now: datetime, zone: tzinfo | None
) -> ListeningScreen | None:
    """A year of weeks ending in the current one, or the weeks since the
    history began. A listen counts toward the day it began on. None for a
    history with nothing in it."""
    if history.began_at is None:
        return None
    today = now.astimezone(zone).date()
    year_ago = today - timedelta(days=WEEKS * _WEEK_DAYS + today.weekday())
    began = history.began_at.astimezone(zone).date()
    first_day = max(year_ago, began)
    minutes = _daily_minutes(history.listens, first_day, today, zone)
    window = "in the past year" if first_day == year_ago else f"since {_day(began)}"
    return ListeningScreen(
        heading=(
            f"{_hours_text(sum(minutes))} of spinning {window}"
            if any(minutes)
            else f"Nothing spun {window}"
        ),
        subheading=_busiest_text(first_day, minutes),
        first_day=first_day,
        minutes=minutes,
    )


WEEKS = 52
"""Before the current week, as a year of contributions is drawn."""


_RECENT_RECORDS = 10
"""How far back to look for a record with a place known, the most recent first."""


def recently_played(
    history: History, releases: Iterable[Release], *, count: int
) -> list[Release]:
    """The records played most recently, the latest first, as the collection
    has them."""
    latest: dict[int, datetime] = {}
    for release_id, played_at in history.each_play():
        latest[release_id] = max(played_at, latest.get(release_id, played_at))
    by_id = {release.discogs_id: release for release in releases}
    newest_first = sorted(
        latest, key=lambda release_id: latest[release_id], reverse=True
    )
    return [by_id[release_id] for release_id in newest_first if release_id in by_id][
        :count
    ]


def making_companies(release: Release) -> list[Company]:
    return [company for company in release.companies if company.role in STAGE_ROLES]


STAGE_ROLES = {
    "Recorded At": Stage.RECORDED,
    "Overdubbed At": Stage.RECORDED,
    "Mixed At": Stage.MIXED,
    "Edited At": Stage.MIXED,
    "Mastered At": Stage.MASTERED,
    "Remastered At": Stage.MASTERED,
    "Lacquer Cut At": Stage.CUT,
    "Plated At": Stage.PLATED,
    PRESSED_BY: Stage.PRESSED,
    "Printed By": Stage.PRINTED,
}
"""The roles Discogs credits a company with that name where a stage happened. The
rest, a copyright or a distributor, name an office."""


def origins_screen(
    release: Release, places: Mapping[int, Place], home: Place | None
) -> OriginsScreen | None:
    """One origin a company, with every stage the record credits it with.
    None where no company the record credits with a stage is placed."""
    stages: dict[int, list[Stage]] = {}
    names: dict[int, str] = {}
    for company in making_companies(release):
        if company.discogs_id not in places:
            continue
        stage = STAGE_ROLES[company.role]
        company_stages = stages.setdefault(company.discogs_id, [])
        if stage not in company_stages:
            company_stages.append(stage)
        names[company.discogs_id] = _without_disambiguation(company.name)
    if not stages:
        return None
    order = list(Stage)
    origins = sorted(
        (
            Origin(
                company=names[company_id],
                stages=tuple(sorted(company_stages, key=order.index)),
                place=places[company_id],
            )
            for company_id, company_stages in stages.items()
        ),
        key=lambda origin: order.index(origin.stages[0]),
    )
    return OriginsScreen(
        title=release.title, artist=release.artist, origins=tuple(origins), home=home
    )


def _without_disambiguation(name: str) -> str:
    """Discogs numbers a second company of one name: "Sound City (2)"."""
    return _DISAMBIGUATION_RE.sub("", name)


_DISAMBIGUATION_RE = re.compile(r" \(\d+\)$")


def distance_screen(
    history: History,
    releases: Iterable[Release],
    home: Place | None,
    now: datetime,
    zone: tzinfo | None,
    *,
    units: Units = Units.IMPERIAL,
) -> DistanceScreen | None:
    """The groove traced since the history began, with a city as far from
    ``home`` where one is. None for a history with nothing in it."""
    if history.began_at is None:
        return None
    by_id = {release.discogs_id: release for release in releases}
    groove = groove_traced(
        history.playbacks, lambda playback: _format_of(playback, by_id)
    )
    began = history.began_at.astimezone(zone).date()
    window = f"since {_day(began, today=now.astimezone(zone).date())}"
    if not groove.turns:
        return DistanceScreen(heading=f"Nothing spun {window}", subheading=None)
    city = None if home is None else city_as_far(groove.km, home)
    turns = f"{groove.turns:,} {_plural(groove.turns, 'turn')} of the platter"
    return DistanceScreen(
        heading=f"{units.text(groove.km)} of groove {window}",
        subheading=(
            f"{turns}."
            if city is None
            else f"{turns}, far enough to reach {city.name}!"
        ),
    )


def _format_of(playback: PlaybackLine, by_id: dict[int, Release]) -> VinylFormat | None:
    release = by_id.get(playback.release_id) if playback.release_id else None
    if release is None or playback.side is None:
        return None
    return release.format_of(playback.side)


def _daily_minutes(
    listens: Iterable[ListenLine], first_day: date, last_day: date, zone: tzinfo | None
) -> tuple[int, ...]:
    """Minutes listened on each day from ``first_day`` through ``last_day``."""
    seconds = [0.0] * ((last_day - first_day).days + 1)
    for listen in listens:
        day = (listen.started_at.astimezone(zone).date() - first_day).days
        if 0 <= day < len(seconds):
            seconds[day] += (listen.ends_at - listen.started_at).total_seconds()
    return tuple(round(day_s / 60) for day_s in seconds)


def _hours_text(minutes: int) -> str:
    if minutes < 60:
        return _counted(minutes, "minute")
    return _counted(round(minutes / 60), "hour")


def _busiest_text(first_day: date, minutes: tuple[int, ...]) -> str | None:
    played_days = sum(1 for day_minutes in minutes if day_minutes)
    if not played_days:
        return None
    most = max(minutes)
    busiest = first_day + timedelta(days=minutes.index(most))
    return (
        f"{_counted(played_days, 'day')} with a record on. "
        f"The busiest was {_day(busiest)} with {_length_text(most)}."
    )


def _length_text(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _day(day: date, *, today: date | None = None) -> str:
    """Month first, as a US date is written: October 14. A day in a year
    other than ``today``'s names its year."""
    if today is not None and day.year != today.year:
        return f"{day:%B} {day.day}, {day.year}"
    return f"{day:%B} {day.day}"


def _counted(count: int, noun: str) -> str:
    return f"{count} {_plural(count, noun)}"


def _plural(count: int, noun: str) -> str:
    return noun if count == 1 else f"{noun}s"


def night_left(
    at: datetime, zone: tzinfo | None, *, start_hour: int, end_hour: int
) -> timedelta | None:
    """How long the night ``at`` falls in has left to run, or None outside
    it. A start after the end is a night across midnight."""
    local = at.astimezone(zone)
    hour = local.hour
    if not _in_night(hour, start_hour, end_hour):
        return None
    end_day = local.date() if hour < end_hour else local.date() + timedelta(days=1)
    ends = _at_local(datetime.combine(end_day, time(end_hour)), zone)
    # Subtracted as instants, so a clock change inside the night counts.
    return ends - at


def _in_night(hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return start_hour != end_hour and (hour >= start_hour or hour < end_hour)


def _at_local(wall_time: datetime, zone: tzinfo | None) -> datetime:
    """The instant ``wall_time`` reads on the clock in ``zone``, by the offset
    in force then. None reads it by the system's rules."""
    return wall_time.astimezone() if zone is None else wall_time.replace(tzinfo=zone)
