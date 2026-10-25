"""Every default here fires no shape, so a record built with one field set says
one thing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from now_spinning.collection.release import Company, Personnel, Release, Track


def filler(count: int, *, seconds: int = 120) -> list[Release]:
    return [
        release(
            1000 + n,  # above any id a test names, so padding never collides
            artist=f"Filler {n}",
            tracks=[("A1", f"Filler track {n}", seconds)],
            original_year=2000,
        )
        for n in range(count)
    ]


TrackSpec = tuple[str, str, int | None]


def release(
    discogs_id: int = 1,
    *,
    artist: str | None = "Artist",
    title: str | None = None,
    tracks: Sequence[TrackSpec] = (("A1", "Opener", 180),),
    guests: Mapping[str, Sequence[str]] | None = None,
    personnel: Mapping[str, Sequence[Personnel]] | None = None,
    year: int | None = None,
    original_year: int | None = None,
    companies: Sequence[Company] = (),
    styles: Sequence[str] = (),
    added: str | None = None,
    master_id: int | None = None,
) -> Release:
    guests_by_position = guests or {}
    personnel_by_position = personnel or {}
    return Release(
        discogs_id=discogs_id,
        title=title or f"Record {discogs_id}",
        artist=artist,
        tracks=tuple(
            Track(
                position=position,
                title=track_title,
                duration_ms=None if seconds is None else seconds * 1000,
                artists=tuple(guests_by_position.get(position, ())),
                personnel=tuple(personnel_by_position.get(position, ())),
            )
            for position, track_title, seconds in tracks
        ),
        year=year,
        original_year=original_year,
        companies=tuple(companies),
        styles=tuple(styles),
        date_added=added,
        master_id=master_id,
    )
