from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, tzinfo

from now_spinning.collection.places import Geography
from now_spinning.collection.release import Release
from now_spinning.facts import FactContext
from now_spinning.history import History

NOW = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)
BEGAN = datetime(2024, 3, 1, tzinfo=UTC)
LONG_AFTER = BEGAN + timedelta(days=1000)


def fact_context(
    release: Release,
    side: str,
    collection: Iterable[Release] = (),
    *,
    history: History | None = None,
    now: datetime = NOW,
    side_started_at: datetime | None = None,
    geography: Geography | None = None,
    zone: tzinfo = UTC,
) -> FactContext:
    """A side of ``release`` ending at ``now``, having gone on then unless
    ``side_started_at`` says otherwise, in UTC unless ``zone`` says otherwise."""
    return FactContext(
        release=release,
        side=side,
        collection=collection,
        history=History() if history is None else history,
        now=now,
        side_started_at=now if side_started_at is None else side_started_at,
        geography=geography,
        zone=zone,
    )
