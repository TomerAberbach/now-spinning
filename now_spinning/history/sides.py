from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from .lines import ListenLine, PlaybackLine


def assigned(
    playbacks: Sequence[PlaybackLine], listens: Iterable[ListenLine]
) -> tuple[list[list[ListenLine]], list[ListenLine]]:
    """The listens on each playback, which are given oldest first, and the
    listens on none, each oldest first. A listen is on one playback at most."""
    starts = [playback.started_at for playback in playbacks]
    on_playbacks: list[list[ListenLine]] = [[] for _ in playbacks]
    apart: list[ListenLine] = []
    for listen in sorted(listens, key=lambda listen: listen.started_at):
        at = _heard_on(listen, playbacks, starts)
        (apart if at is None else on_playbacks[at]).append(listen)
    return on_playbacks, apart


def _heard_on(
    listen: ListenLine, playbacks: Sequence[PlaybackLine], starts: Sequence[datetime]
) -> int | None:
    """The playback the listen ended on, since a fingerprint can date a track
    dropped into partway from before the needle drop, or from inside the side
    before. Otherwise the one it overlaps most."""
    after = bisect_right(starts, listen.ends_at)
    overlaps = {
        at: min(listen.ends_at, playbacks[at].ends_at)
        - max(listen.started_at, playbacks[at].started_at)
        for at in range(max(0, after - _SIDES_A_LISTEN_REACHES), after)
        if of_one_record(playbacks[at].release_id, listen.release_id)
    }
    ended_on = [
        at
        for at in overlaps
        if playbacks[at].started_at < listen.ends_at <= playbacks[at].ends_at
    ]
    if ended_on:
        return ended_on[-1]
    most = max(overlaps, key=overlaps.__getitem__, default=None)
    if most is None or overlaps[most] < timedelta(0):
        return None
    return most


_SIDES_A_LISTEN_REACHES = 3
"""Back from its end, past a needle lifted and dropped again within the track."""


def of_one_record(release_id: int | None, other_id: int | None) -> bool:
    """Whether the two can be of one record, which an unidentified one can."""
    return release_id is None or other_id is None or release_id == other_id
