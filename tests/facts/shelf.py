"""Records to build a shelf out of, for the shapes that compare against one.

A test names the positions, titles and lengths its own case turns on, and
nothing else: every default here is chosen to fire no shape, so a record
built with one field set says one thing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from now_spinning.collection.release import Company, Credit, Release, Track

# A track spec: its position, its title, and how long it runs in seconds.
# None where the release publishes no duration for it.
TrackSpec = tuple[str, str, int | None]


def release(
    discogs_id: int = 1,
    *,
    artist: str = "Artist",
    title: str | None = None,
    tracks: Sequence[TrackSpec] = (("A1", "Opener", 180),),
    guests: Mapping[str, Sequence[str]] | None = None,
    credits: Mapping[str, Sequence[Credit]] | None = None,
    year: int | None = None,
    original_year: int | None = None,
    companies: Sequence[Company] = (),
    styles: Sequence[str] = (),
    added: str | None = None,
    release_credits: Sequence[Credit] = (),
) -> Release:
    """A release with the tracklist a test names.

    ``guests`` credits a track to someone other than the act, by position,
    the way Discogs does on the records where the release credit misleads.
    ``credits`` names who played on a track, also by position.
    """
    by = guests or {}
    played = credits or {}
    return Release(
        discogs_id=discogs_id,
        title=title or f"Record {discogs_id}",
        artist=artist,
        tracks=tuple(
            Track(
                position=position,
                index=0,
                title=track_title,
                duration_ms=None if seconds is None else seconds * 1000,
                artists=tuple(by.get(position, ())),
                credits=tuple(played.get(position, ())),
            )
            for position, track_title, seconds in tracks
        ),
        year=year,
        original_year=original_year,
        companies=tuple(companies),
        styles=tuple(styles),
        date_added=added,
        credits=tuple(release_credits),
    )


def filler(count: int, *, seconds: int = 120) -> list[Release]:
    """Records that exist to give the shelf a size, and say nothing.

    Their ids start well above the ones a test names, so padding a shelf
    cannot collide with the record under test.
    """
    return [
        release(
            1000 + n,
            artist=f"Filler {n}",
            tracks=[("A1", f"Filler track {n}", seconds)],
        )
        for n in range(count)
    ]
