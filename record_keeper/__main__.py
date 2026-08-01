"""Entry point: load config, wire components, run, handle signals."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING

from . import journal
from .args import Args, parse_args
from .audio.capture import AudioSource, AudioStalled
from .catalog.collection import Collection, InMemoryCollection
from .catalog.discogs import AsPublished, DiscogsLibrary, load_or_fetch_collection
from .catalog.durations import (
    DurationCache,
    TimedCollection,
    build_report,
    format_report,
)
from .catalog.refresh import RefreshingCollection
from .config import Config, load_config
from .identify.acrcloud import AcrClient
from .identify.identification import Identifier
from .journal import records
from .notify.sinks import EventDispatcher, EventSink
from .notify.webhook import WebhookSink
from .service import ServiceNotifier
from .session import Session, build_album

if TYPE_CHECKING:
    from .audio.recorder import WavRecorder


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_main(argv))


async def _main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _configure_logging(args.verbose)
    started_at = datetime.now(UTC)
    config = load_config(args.config)
    _open_journal(config, args, started_at)
    _warn_if_clock_is_unset(args.config)

    if args.durations_report:
        print(_durations_report(config))
        return 0
    collection = _build_collection(args, config)

    identifier = _build_identifier(config)
    event_dispatcher = EventDispatcher(_build_sinks(config))
    source, recorder = _build_audio_source(args, config)
    session = Session(
        config,
        source,
        build_album(config, source, collection, identifier, event_dispatcher),
    )

    notifier = ServiceNotifier()
    _install_signal_handlers(session, notifier, collection)
    return await _run_session(session, notifier, identifier, recorder, collection)


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # urllib3's DEBUG log prints full request URLs, including the Discogs
    # token query param. Hold it at INFO even in verbose mode.
    logging.getLogger("urllib3").setLevel(logging.INFO)


def _open_journal(config: Config, args: Args, started_at: datetime) -> None:
    """Start this run's journal (see docs/journal.md).

    Without the files it renders to the terminal alone, which is all a
    durations report wants.

    Verbosity is ignored here, because ``-v`` controls only what reaches the
    terminal while the journal records everything.
    """
    if not config.journal.enabled or args.durations_report:
        journal.configure()
        return
    journal.start(
        config.journal.dir,
        started_at,
        keep=config.journal.keep_sessions,
        version=_version(),
        config=config.snapshot(),
        wav=args.record,
    )


def _version() -> str:
    try:
        return version("record-keeper")
    except PackageNotFoundError:
        return "unknown"


def _warn_if_clock_is_unset(config_path: str) -> None:
    """Warn when the wall clock predates a file that already exists.

    Every webhook contains an ``occurred_at`` read from the wall clock, and a
    Pi has no battery-backed one. Booting without a network leaves the clock at
    whatever fake-hwclock restored, so the first events of a session can be
    stamped hours or years off. The config file's own timestamp is a lower
    bound on the present that needs no hardcoded date. The service unit orders
    itself after time-sync.target, so this catches the boots where the sync
    never happened.
    """
    try:
        written_at = datetime.fromtimestamp(Path(config_path).stat().st_mtime, UTC)
    except OSError:
        return
    now = datetime.now(UTC)
    if now < written_at:
        journal.write(
            records.ClockUnset(
                now=now.isoformat(), config_written_at=written_at.isoformat()
            )
        )


def _durations_report(config: Config) -> str:
    """Render what the observed durations say about the Discogs tracklists.

    The comparison is against the raw Discogs view rather than the collection,
    so an observation the overlay would have filled in still reads as the gap
    it is.
    """
    durations = DurationCache(config.discogs.durations_cache_path)
    return format_report(build_report(_fetch_collection(config), durations))


def _build_collection(args: Args, config: Config) -> Collection:
    """Fetch the collection and stack the wrappers that make it one.

    The order is fixed: the refresh sits below the overlay, so what it fetches
    is what gets written to the collection cache, and a measured duration never
    returns from it looking like one Discogs published.
    """
    durations = DurationCache(config.discogs.durations_cache_path)
    published = InMemoryCollection(list(_fetch_collection(config)))
    return TimedCollection(_kept_current(published, args, config), durations)


def _fetch_collection(config: Config) -> AsPublished:
    """Return the raw Discogs view, before anything overlays it."""
    fetched = load_or_fetch_collection(config.discogs, config.secrets.discogs_token)
    journal.write(records.CollectionLoaded(releases=len(fetched)))
    return fetched


def _kept_current(
    collection: InMemoryCollection, args: Args, config: Config
) -> Collection:
    """Wrap the collection in whatever keeps it current.

    A replay is offline and its collection is whatever the example fixed, so
    there is nothing to keep current: the collection is handed back as it is,
    and refuses a request for additions rather than having a caller hold an
    identification for a fetch nobody makes.
    """
    if args.file:
        return collection
    return RefreshingCollection(
        collection,
        DiscogsLibrary(config.discogs, config.secrets.discogs_token),
        config.discogs,
    )


def _build_identifier(config: Config) -> Identifier:
    return AcrClient(
        config.identify,
        config.secrets.acr_access_key,
        config.secrets.acr_access_secret,
        host=config.secrets.acr_host,
    )


def _build_sinks(config: Config) -> list[EventSink]:
    """Return one sink per enabled feature.

    Event sinks are the plugin point: anything reacting to playback events (a
    now-playing display, a scrobbler) implements EventSink and joins this list.
    """
    sinks: list[EventSink] = []
    if config.webhook.enabled:
        sinks.append(WebhookSink(config.webhook))
    if config.eink.enabled:
        from .notify.eink import EinkSink

        sinks.append(EinkSink(config.eink))
    return sinks


def _build_audio_source(
    args: Args, config: Config
) -> tuple[AudioSource, WavRecorder | None]:
    """Return (source, recorder). The recorder is None unless --record is set."""
    if args.file:
        from .audio.source_file import FileSource

        return FileSource(args.file, loop=args.loop), None
    from .audio.capture import DeviceCapture

    if args.record:
        from .audio.recorder import WavRecorder

        recorder = WavRecorder(
            args.record, config.audio.sample_rate, config.audio.channels
        )
        return DeviceCapture(config.audio, on_block=recorder.on_block), recorder
    return DeviceCapture(config.audio), None


def _install_signal_handlers(
    session: Session,
    notifier: ServiceNotifier,
    collection: Collection,
) -> None:
    """Route the signals a service receives to the components that handle them.

    Handled on the loop rather than between bytecodes, so a signal cannot land
    in the middle of a step and leave half of one behind.
    """

    def _handle_signal(signum: int) -> None:
        journal.write(records.SessionSignal(signum=signum))
        # Before the teardown rather than after it: stopping the sinks can take
        # longer than the watchdog deadline, and until the manager is told this
        # is a shutdown it reads the silence as a hung loop and kills the
        # process.
        notifier.stopping()
        session.stop()

    def _handle_refresh_signal(signum: int) -> None:
        journal.write(records.CollectionRefreshRequested(signum=signum))
        collection.request_full_refresh()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, _handle_signal, signum)
    # A full pass on demand, for pulling a Discogs metadata edit through
    # without waiting out the TTL or restarting the service.
    loop.add_signal_handler(signal.SIGHUP, _handle_refresh_signal, signal.SIGHUP)


async def _run_session(
    session: Session,
    notifier: ServiceNotifier,
    identifier: Identifier,
    recorder: WavRecorder | None,
    collection: Collection,
) -> int:
    """Start the background pieces, run until stopped, then tear everything down."""
    reason = "stopped"
    try:
        async with AsyncExitStack() as stack:
            await _start_background_pieces(stack, identifier, recorder, collection)
            notifier.ready()
            try:
                await session.run(heartbeat=notifier.ping)
            except AudioStalled as stall:
                # The device is gone, and a restart re-opens it. Report failure
                # so the service manager restarts the service.
                journal.write(records.AudioStalled(detail=str(stall)))
                reason = "audio_stalled"
                return 1
            finally:
                # Before the teardown rather than after it: stopping the sinks
                # can take longer than the watchdog deadline, and until the
                # manager is told this is a shutdown it reads the silence as a
                # hung loop and kills the process.
                notifier.stopping()
    finally:
        journal.write(records.SessionStopped(reason=reason))
        journal.close()
    return 0


async def _start_background_pieces(
    stack: AsyncExitStack,
    identifier: Identifier,
    recorder: WavRecorder | None,
    collection: Collection,
) -> None:
    """Start what outlives a single step, each released on the way back out."""
    stack.push_async_callback(identifier.aclose)
    if recorder is not None:
        await recorder.start()
        stack.push_async_callback(recorder.stop)
    await stack.enter_async_context(collection)


if __name__ == "__main__":
    sys.exit(main())
