"""Parse Discogs tracklist positions and durations into structured form."""

from __future__ import annotations

import re

from ..models import Track

# A Discogs position is typically a side letter followed by a number ("A1",
# "B12"), but vinyl also uses bare numbers, dotted forms ("1-1"), and CD-style
# digits. We extract a leading alphabetic "side" when present.
_SIDE_RE = re.compile(r"^([A-Za-z]+)")
# Optional hours, then minutes and seconds: matches both "3:45" and "1:02:33".
_DURATION_RE = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")


def parse_side(position: str) -> str:
    """Return the side letter(s) of a position, or "" when absent."""
    match = _SIDE_RE.match(position.strip())
    return match.group(1).upper() if match else ""


def parse_duration_ms(duration: str | None) -> int | None:
    """Parse a Discogs duration string ("3:45", "1:02:33") into milliseconds.

    Returns ``None`` for blank/unparseable values so callers can fall back to
    ACR data or an estimate.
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


def build_tracks(raw_tracklist: list[dict]) -> tuple[Track, ...]:
    """Convert raw Discogs tracklist entries into :class:`Track` objects.

    Each ``entry`` exposes ``position``, ``title``, and an optional ``duration``
    (the shape ``python3-discogs-client`` returns, also easy to build in
    fixtures). Headings and index tracks (blank position) are skipped.
    """
    tracks: list[Track] = []
    index = 0
    for entry in raw_tracklist:
        position = (entry.get("position") or "").strip()
        title = (entry.get("title") or "").strip()
        if not position:
            # Headings / index tracks carry no playable position.
            continue
        index += 1
        tracks.append(
            Track(
                position=position,
                side=parse_side(position),
                index=index,
                title=title,
                duration_ms=parse_duration_ms(entry.get("duration")),
            )
        )
    return tuple(tracks)
