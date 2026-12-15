"""The history's lines: how each kind is written and read. A line is read as
written, with no judgment on what it means."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from ..files import as_object, integer, moment, stamp
from ..playback import Fact, IdentifiedAs, ReleaseInfo
from .files import append, documents, path_for, replace_line
from .listens import Identity, Listen, Playback


def write_listen(directory: Path, listen: Listen) -> Path:
    return append(directory, _listen_document(listen), at=listen.started_at)


def correct_listen(directory: Path, listen: Listen) -> tuple[Path, bool]:
    """Replaces the line of the listen that ran when ``listen`` did."""
    path = path_for(directory, listen.started_at)
    found = replace_line(
        path,
        _ran(LISTEN, listen.started_at, listen.ended_at),
        _listen_document(listen),
    )
    return path, found


def _listen_document(listen: Listen) -> dict[str, Any]:
    identity = listen.identity
    return _document(
        LISTEN,
        listen.started_at,
        _identified_release(identity),
        ended_at=listen.ended_at,
        track=identity and asdict(identity.track),
        anchored_by=identity
        and ("fingerprint" if identity.fingerprint else "tracklist"),
        title_similarity=identity and identity.title_similarity,
        corrected=listen.corrected,
        ended_side=listen.ended_side,
        identified_as=listen.identified_as and asdict(listen.identified_as),
    )


def write_playback(directory: Path, playback: Playback) -> Path:
    return append(directory, _playback_document(playback), at=playback.started_at)


def correct_playback(directory: Path, playback: Playback) -> tuple[Path, bool]:
    """Replaces the line of the playback that ran when ``playback`` did."""
    path = path_for(directory, playback.started_at)
    found = replace_line(
        path,
        _ran(PLAYBACK, playback.started_at, playback.ended_at),
        _playback_document(playback),
    )
    return path, found


def _ran(
    kind: str, started_at: datetime, ended_at: datetime
) -> Callable[[dict[str, Any]], bool]:
    started, ended = stamp(started_at), stamp(ended_at)
    return lambda line: (
        line.get("kind") == kind
        and line.get("started_at") == started
        and line.get("ended_at") == ended
    )


def _playback_document(playback: Playback) -> dict[str, Any]:
    identity = playback.identity
    return _document(
        PLAYBACK,
        playback.started_at,
        _identified_release(identity),
        ended_at=playback.ended_at,
        side=identity and identity.track.side,
        listens=playback.listens,
        ended_side=playback.ended_side,
    )


def _identified_release(identity: Identity | None) -> dict[str, Any] | None:
    return None if identity is None else _release(identity.release)


def write_fact(directory: Path, release: ReleaseInfo, fact: Fact, at: datetime) -> Path:
    return append(
        directory,
        _document(
            FACT,
            at,
            _release(release),
            fact={"text": fact.text, "shape": fact.shape, "group": fact.group},
        ),
        at=at,
    )


def write_suggestion(
    directory: Path,
    suggested_release: ReleaseInfo,
    *,
    after_release: ReleaseInfo,
    at: datetime,
) -> Path:
    return append(
        directory,
        _document(
            SUGGESTION, at, _release(suggested_release), after=_release(after_release)
        ),
        at=at,
    )


def _document(
    kind: str,
    started_at: datetime,
    release: dict[str, Any] | None,
    *,
    ended_at: datetime | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """The fields every kind shares, then ``fields``, in the order every line
    has been written in."""
    return {
        "v": SCHEMA,
        "kind": kind,
        "started_at": stamp(started_at),
        **({} if ended_at is None else {"ended_at": stamp(ended_at)}),
        "release": release,
        **fields,
    }


def _release(release: ReleaseInfo) -> dict[str, Any]:
    return {
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
    }


@dataclass(frozen=True)
class _Timed:
    started_at: datetime
    ended_at: datetime | None

    @property
    def ends_at(self) -> datetime:
        """``ended_at``, or ``started_at`` where no end was written."""
        return self.ended_at or self.started_at

    @property
    def seconds(self) -> float:
        """How long it ran, nothing where no end was written."""
        return (self.ends_at - self.started_at).total_seconds()


@dataclass(frozen=True)
class ListenLine(_Timed):
    release_id: int | None
    duration_ms: int | None
    ended_side: bool
    release: ReleaseInfo | None = None
    """None where the line names the release without a title."""
    position: str | None = None
    title: str | None = None
    """The track's."""
    corrected: bool = False
    """A later identification named it or placed its start."""
    identified_as: IdentifiedAs | None = None


@dataclass(frozen=True)
class PlaybackLine(_Timed):
    release_id: int | None
    side: str | None
    release: ReleaseInfo | None = None
    """None where the line names the release without a title."""
    ended_side: bool = False
    """Whether it played to the run-out."""
    listens: int = 0


@dataclass(frozen=True)
class SuggestionLine:
    started_at: datetime
    release_id: int
    release: ReleaseInfo | None = None
    """None where the line names the release without an artist and a title."""
    after_release_id: int | None = None
    after: ReleaseInfo | None = None
    """None where the line names it without a title."""


@dataclass(frozen=True)
class FactLine:
    started_at: datetime
    release_id: int
    shape: str | None
    group: str | None
    text: str | None = None


@dataclass(frozen=True)
class Lines:
    began_at: datetime | None = None
    """The earliest ``started_at`` of any kind."""
    listens: tuple[ListenLine, ...] = ()
    playbacks: tuple[PlaybackLine, ...] = ()
    suggestions: tuple[SuggestionLine, ...] = ()
    facts: tuple[FactLine, ...] = ()


def read_month(path: Path) -> Lines:
    began_at: datetime | None = None
    read: list[_Line] = []
    for document in documents(path):
        started_at = moment(document.get("started_at"))
        if started_at is None:
            continue
        if began_at is None or started_at < began_at:
            began_at = started_at
        line = _line(document, started_at)
        if line is not None:
            read.append(line)
    return Lines(
        began_at=began_at,
        listens=tuple(line for line in read if isinstance(line, ListenLine)),
        playbacks=tuple(line for line in read if isinstance(line, PlaybackLine)),
        suggestions=tuple(line for line in read if isinstance(line, SuggestionLine)),
        facts=tuple(line for line in read if isinstance(line, FactLine)),
    )


def merged(months: Iterable[Lines]) -> Lines:
    every = list(months)
    return Lines(
        began_at=min(
            (month.began_at for month in every if month.began_at is not None),
            default=None,
        ),
        listens=tuple(line for month in every for line in month.listens),
        playbacks=tuple(line for month in every for line in month.playbacks),
        suggestions=tuple(line for month in every for line in month.suggestions),
        facts=tuple(line for month in every for line in month.facts),
    )


_Line = ListenLine | PlaybackLine | SuggestionLine | FactLine


def _line(document: dict[str, Any], started_at: datetime) -> _Line | None:
    """The line ``document`` holds, or None where its kind is unknown or it
    names no release a suggestion or a fact must name."""
    release_id = _release_id(document)
    ended_at = moment(document.get("ended_at"))
    kind = document.get("kind")
    if kind == LISTEN:
        track = as_object(document.get("track"))
        return ListenLine(
            started_at,
            ended_at,
            release_id,
            _duration_ms(track),
            document.get("ended_side") is True,
            _release_info(document.get("release")),
            _text(track, "position"),
            _text(track, "title"),
            document.get("corrected") is True,
            _identified_as(document),
        )
    if kind == PLAYBACK:
        return PlaybackLine(
            started_at,
            ended_at,
            release_id,
            _text(document, "side"),
            _release_info(document.get("release")),
            document.get("ended_side") is True,
            integer(document.get("listens")) or 0,
        )
    if release_id is None:
        return None
    if kind == SUGGESTION:
        return SuggestionLine(
            started_at,
            release_id,
            _release_info(document.get("release")),
            _release_id(document, "after"),
            _release_info(document.get("after")),
        )
    if kind == FACT:
        fact_document = as_object(document.get("fact"))
        return FactLine(
            started_at,
            release_id,
            _text(fact_document, "shape"),
            _text(fact_document, "group"),
            _text(fact_document, "text"),
        )
    return None


def _release_id(document: dict[str, Any], key: str = "release") -> int | None:
    release = document.get(key)
    if not isinstance(release, dict):
        return None
    return integer(cast("dict[str, Any]", release).get("discogs_id"))


def _release_info(value: Any) -> ReleaseInfo | None:
    release = as_object(value)
    discogs_id = integer(release.get("discogs_id"))
    title = _text(release, "title")
    if discogs_id is None or title is None:
        return None
    return ReleaseInfo(
        discogs_id=discogs_id,
        artist=_text(release, "artist"),
        title=title,
        cover_image=None,
    )


def _identified_as(line: dict[str, Any]) -> IdentifiedAs | None:
    identified_as = as_object(line.get("identified_as"))
    artist, title = _text(identified_as, "artist"), _text(identified_as, "title")
    if artist is None or title is None:
        return None
    return IdentifiedAs(artist, title, _duration_ms(identified_as))


def _duration_ms(track: dict[str, Any]) -> int | None:
    duration_ms = integer(track.get("duration_ms"))
    return duration_ms if duration_ms is not None and duration_ms > 0 else None


def _text(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) and value else None


SCHEMA = 1
LISTEN = "listen"
PLAYBACK = "playback"
FACT = "fact"
SUGGESTION = "suggestion"
