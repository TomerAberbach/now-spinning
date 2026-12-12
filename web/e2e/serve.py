"""The web app over an install made up for the end-to-end tests, with the process
that listens played by the parts of it the web app reaches."""

import asyncio
import sys
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning import journal
from now_spinning.audio.recorder import Recorder
from now_spinning.collection.cache import Fetched, JsonReleaseCache, release_cache_path
from now_spinning.collection.release import (
    RECORDED_AT,
    Company,
    Personnel,
    Release,
    Track,
)
from now_spinning.collection.source import AsPublished
from now_spinning.config import Config
from now_spinning.control import (
    ControlServer,
    PanelPicture,
    QueueReply,
    ScreenControl,
    ScreenQueued,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from now_spinning.history.lines import write_listen, write_playback
from now_spinning.history.listens import Identity, Listen, Playback
from now_spinning.idle_slot import IdleSlot
from now_spinning.journal.entries import Levels
from now_spinning.live_state import LiveObserver, PanelStatus
from now_spinning.playback import NowPlayingSnapshot, TrackIdentified, TrackInfo
from now_spinning.progress import Report
from now_spinning.renewal import Renewable, Renewals
from now_spinning.web.server import serve

NOW = datetime.now(UTC)


def main() -> None:
    directory = Path(tempfile.mkdtemp(dir="/tmp"))
    releases = collection()
    JsonReleaseCache(release_cache_path(directory / "cache"), []).save(
        Fetched(AsPublished(releases), NOW)
    )
    for days, release in enumerate(releases):
        for play in range(2):
            put_on(
                directory / "history",
                release,
                NOW - timedelta(days=days + 9 * play, hours=2),
            )
    config = Config.model_validate(
        {
            "cache_dir": directory / "cache",
            "control_socket": directory / "control.sock",
            "history": {"enabled": True, "dir": directory / "history"},
            "suggestions": {"enabled": True},
            "web": {"enabled": True, "port": int(sys.argv[1])},
        }
    )
    threading.Thread(
        target=lambda: asyncio.run(listen(config, releases[0])), daemon=True
    ).start()
    serve(config)


def collection() -> list[Release]:
    names = [
        ("Kind of Blue", "Miles Davis", 1959, "Jazz", "Modal"),
        ("Moanin'", "Art Blakey", 1959, "Jazz", "Hard Bop"),
        ("Saturday Night Fever", None, 1977, "Electronic", "Disco"),
        ("Homogenic", "Björk", 1997, "Electronic", "Leftfield"),
        ("Spirit of Eden", "Talk Talk", 1988, "Rock", "Post Rock"),
    ]
    return [
        Release(
            discogs_id=at,
            title=title,
            artist=artist,
            year=year + 20,
            original_year=year,
            genres=(genre,),
            styles=(style,),
            date_added=f"2025-0{at}-01T00:00:00Z",
            tracks=tuple(
                Track(
                    f"{side}{number}",
                    f"{title} {side}{number}",
                    300_000,
                    personnel=PERSONNEL.get(genre, ()),
                )
                for side in "AB"
                for number in (1, 2)
            ),
            companies=(Company(7, "30th Street Studio", RECORDED_AT),),
        )
        for at, (title, artist, year, genre, style) in enumerate(names, start=1)
    ]


PERSONNEL = {
    "Jazz": (Personnel("Bill Evans", "Piano"),),
    "Electronic": (Personnel("Björk", "Vocals"),),
}


def put_on(history: Path, release: Release, at: datetime) -> None:
    track = release.tracks[0]
    identity = Identity(
        release.info(),
        TrackInfo("A", track.position, 1, track.title, track.duration_ms),
        fingerprint=True,
        title_similarity=None,
    )
    ended_at = at + timedelta(minutes=5)
    write_listen(history, Listen(at, ended_at, identity, False, True))
    write_playback(history, Playback(at, ended_at, identity, 1, True))


async def listen(config: Config, release: Release) -> None:
    observer = LiveObserver()
    screens = Screens(observer)

    async def renewed(report: Report) -> str | None:
        report(1, 5)
        await asyncio.sleep(0.5)
        return None

    async with (
        observer,
        Renewals({Renewable.COLLECTION: renewed}, observer.show_renewals) as renewals,
        ControlServer(
            config.control_socket,
            Recorder(None),
            observer,
            renewals,
            screens=screens,
        ),
    ):
        first, second = (
            TrackInfo("A", track.position, track.index, track.title, track.duration_ms)
            for track in release.tracks[:2]
        )
        observer.play(
            TrackIdentified(
                NOW,
                NowPlayingSnapshot(release.info(), first, 90_000, None, None, second),
            )
        )
        screens.publish()
        journal.write(Levels(block_ms=100, dbfs=(-24.0,), floor=-71.0))
        await asyncio.Event().wait()


class Screens(ScreenControl):
    def __init__(self, observer: LiveObserver):
        self._observer = observer
        self._queued: IdleSlot | None = None

    def publish(self) -> None:
        self._observer.show_panel(
            PanelStatus(
                showing="card",
                painted_at=NOW,
                painting=None,
                failed=False,
                queued=self._queued,
                next_slot=IdleSlot.CLOCK,
                moves_at=None,
            )
        )

    async def next_screen(self) -> ScreenReply:
        return ScreenShown(IdleSlot.CLOCK)

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        return ScreenShown(slot)

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        replaced, self._queued = self._queued, slot
        self.publish()
        return ScreenQueued(slot, replaced)

    def unqueue_screen(self) -> QueueReply:
        slot, self._queued = self._queued, None
        self.publish()
        return ScreenUnqueued(slot)

    async def picture(self) -> PanelPicture:
        return PanelPicture(None)


if __name__ == "__main__":
    main()
