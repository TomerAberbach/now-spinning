"""Parse Discogs tracklist positions and durations into structured form."""

from __future__ import annotations

import re
from typing import Any

from .release import Track

# Optional hours, then minutes and seconds: matches both "3:45" and "1:02:33".
_DURATION_RE = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")


def parse_duration_ms(duration: str | None) -> int | None:
    """Parse a Discogs duration string ("3:45", "1:02:33") into milliseconds.

    Returns ``None`` for blank or unparseable values.
    """
    if not duration:
        return None
    text = duration.strip()
    if not text:
        return None

    match = _DURATION_RE.match(text)
    if not match:
        return None
    hours = int(match.group(1)) if match.group(1) else 0
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def build_tracks(raw_tracklist: list[dict[str, Any]]) -> tuple[Track, ...]:
    """Convert raw Discogs tracklist entries into :class:`Track` objects.

    Each ``entry`` exposes ``position``, ``title``, an optional ``duration``
    and any ``artists`` credited to the track itself and ``credits`` naming
    who played on it (the shape Discogs serves, also easy to build in
    examples). Headings and index tracks (blank
    position) are skipped.
    """
    tracks: list[Track] = []
    index = 0
    for entry in raw_tracklist:
        position = (entry.get("position") or "").strip()
        title = (entry.get("title") or "").strip()
        if not position:
            continue
        index += 1
        tracks.append(
            Track(
                position=position,
                index=index,
                title=title,
                duration_ms=parse_duration_ms(entry.get("duration")),
                artists=tuple(entry.get("artists") or ()),
                credits=tuple(entry.get("credits") or ()),
            )
        )
    return tuple(tracks)
