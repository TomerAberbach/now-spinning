"""Entry point: load config, wire components, run, handle signals."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__, journal
from .args import Args, parse_args
from .audio.capture import AudioSource, AudioStalledError
from .collection.collection import Collection, InMemoryCollection
from .collection.discogs import AsPublished, DiscogsSource, load_or_fetch_collection
from .collection.durations import (
    DurationCache,
    TimedCollection,
    build_report,
    format_report,
)
from .collection.fetch import FetchingCollection
from .collection.places import Home, PlaceBook
from .config import DEFAULT_CONFIG_NAME, Config, load_config
from .identify.acrcloud import AcrClient
from .identify.identification import Identifier
from .install import service_unit, write_starting_files
from .journal import entries
from .notify.facts import CollectionFactFinder, FactFinder
from .notify.history import HistorySink
from .notify.recommend import HistoryRecommender, Recommender
from .notify.sinks import EventDispatcher, EventSink
from .notify.webhook import WebhookSink
from .process import Process, build_album
from .service import ServiceNotifier, warn_if_clock_is_unset

if TYPE_CHECKING:
    from .audio.recorder import WavRecorder


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command is not None:
        return _run_command(args)
    return asyncio.run(_main(args))


def _run_command(args: Args) -> int:
    """Run a subcommand: what someone does to an install, not with one.

    None of them touches a session, so none of them starts a loop, opens a
    journal or reads a config.
    """
    config_path = Path(args.config)
    if args.command == "init":
        return _init(config_path)
    return _service_unit(config_path)


def _service_unit(config_path: Path) -> int:
    """Print the systemd unit for the install at ``config_path``.

    The config must already be there. The unit restarts the service forever
    under no start limit, so a unit naming a path nobody wrote a config to
    crash-loops on startup. Refusing here reports that before the unit is
    installed.
    """
    if not config_path.exists():
        print(
            f"No config at {config_path.resolve()}. "
            f"Run: now-spinning init --config {config_path}",
            file=sys.stderr,
        )
        return 1
    print(service_unit(config_path))
    return 0


def _init(config_path: Path) -> int:
    written = write_starting_files(config_path)
    for path in written:
        print(f"Wrote {path}")
    if not written:
        print(f"Nothing to write: {config_path.parent} already has both files")
        return 0
    print(
        "Fill in .env (ACR_* and DISCOGS_TOKEN) and edit the config, "
        f"then run: {_how_to_run(config_path)}"
    )
    return 0


def _how_to_run(config_path: Path) -> str:
    """The command that starts a session against this config.

    A config file under its default name is found by running from its own
    directory, and that is how the docs have it. A file under any other name
    must be named on the command line.
    """
    if config_path.name != DEFAULT_CONFIG_NAME:
        return f"now-spinning --config {config_path}"
    if config_path.parent.resolve() == Path.cwd():
        return "now-spinning"
    return f"cd {config_path.parent} && now-spinning"


async def _main(args: Args) -> int:
    _configure_logging(args.verbose)
    started_at = datetime.now(UTC)
    config = load_config(args.config)
    _open_journal(config, args, started_at)
    warn_if_clock_is_unset(args.config)

    if args.durations_report:
        print(await _durations_report(config))
        return 0
    notifier = ServiceNotifier()
    async with notifier.starting_slowly():
        collection = await _build_collection(args, config)

    identifier = _build_identifier(config)
    event_dispatcher = EventDispatcher(_build_sinks(config))
    source, recorder = _build_audio_source(args, config)
    process = Process(
        config,
        source,
        build_album(
            config,
            source,
            collection,
            identifier,
            event_dispatcher,
            recommender=_build_recommender(config, collection),
            fact_finder=_build_fact_finder(config, collection),
        ),
    )

    _install_signal_handlers(process, notifier, collection)
    return await _run_process(process, notifier, identifier, recorder, collection)


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _open_journal(config: Config, args: Args, started_at: datetime) -> None:
    """Start this process's journal (see docs/journal.md).

    Without the files it renders to the terminal alone, which is all a
    durations report wants.

    Verbosity is ignored here, because ``-v`` controls only what reaches the
    terminal while the journal keeps everything.
    """
    if not config.journal.enabled or args.durations_report:
        journal.configure()
        return
    journal.start(
        config.journal.dir,
        started_at,
        keep=config.journal.max_sessions,
        version=__version__,
        config=config.snapshot(),
        wav=args.record,
    )


async def _durations_report(config: Config) -> str:
    """Render what the observed durations say about the Discogs tracklists.

    The comparison is against the raw Discogs view rather than the collection,
    so an observation the overlay would have filled in still reads as the gap
    it is.
    """
    durations = DurationCache(config.discogs.durations_cache_path)
    return format_report(build_report(await _fetch_collection(config), durations))


async def _build_collection(args: Args, config: Config) -> Collection:
    """Fetch the collection and stack the wrappers that make it one.

    The order is fixed: the fetching sits below the overlay, so what it fetches
    is what gets written to the collection cache, and a measured duration never
    returns from it looking like one Discogs published.
    """
    durations = DurationCache(config.discogs.durations_cache_path)
    published = InMemoryCollection(list(await _fetch_collection(config)))
    return TimedCollection(_kept_current(published, args, config), durations)


async def _fetch_collection(config: Config) -> AsPublished:
    """Return the raw Discogs view, before anything overlays it."""
    fetched = await load_or_fetch_collection(
        config.discogs, config.secrets.discogs_token
    )
    journal.write(entries.CollectionLoaded(releases=len(fetched)))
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
    return FetchingCollection(
        collection,
        DiscogsSource(config.discogs, config.secrets.discogs_token),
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
    if config.history.enabled:
        sinks.append(HistorySink(config.history))
    if config.eink.enabled:
        from .notify.eink import EinkSink

        sinks.append(EinkSink(config.eink))
    return sinks


def _build_recommender(config: Config, collection: Collection) -> Recommender | None:
    """What answers "what now" when a record finishes, where it is turned on.

    Not a sink: what it produces rides on the ending itself, so every sink
    receives it. Absent rather than present and silent when it is off.
    """
    if not config.recommend.enabled:
        return None
    return HistoryRecommender(
        config.recommend, collection, history_dir=config.history.dir
    )


def _build_fact_finder(config: Config, collection: Collection) -> FactFinder | None:
    """What answers "what is worth saying" when a side ends, where it is on.

    Not a sink, for the same reason the recommender is not: what it produces
    rides on the ending itself. Absent rather than present and silent when
    it is off.

    A location left unset is a distance nobody can measure rather than one
    nobody wants, so the shapes that would name one name the place instead
    and everything else is unaffected.
    """
    if not config.facts.enabled:
        return None
    home = None
    if config.facts.latitude is not None and config.facts.longitude is not None:
        home = Home(config.facts.latitude, config.facts.longitude)
    return CollectionFactFinder(
        collection,
        places=PlaceBook.read(config.facts.places_cache),
        home=home,
        history_dir=config.history.dir if config.history.enabled else None,
    )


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
    process: Process,
    notifier: ServiceNotifier,
    collection: Collection,
) -> None:
    """Route the signals a service receives to the components that handle them.

    Handled on the loop rather than between bytecodes, so a signal cannot land
    in the middle of a step and leave half of one behind.
    """

    def _handle_signal(signum: int) -> None:
        journal.write(entries.SessionSignal(signum=signum))
        # Before the teardown rather than after it: stopping the sinks can take
        # longer than the watchdog deadline, and until the manager is told this
        # is a shutdown it reads the silence as a hung loop and kills the
        # process.
        notifier.stopping()
        process.stop()

    def _handle_fetch_signal(signum: int) -> None:
        journal.write(entries.CollectionFetchRequested(signum=signum))
        collection.request_full_fetch()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, _handle_signal, signum)
    # A full pass on demand, for pulling a Discogs metadata edit through
    # without waiting out the TTL or restarting the service.
    loop.add_signal_handler(signal.SIGHUP, _handle_fetch_signal, signal.SIGHUP)


async def _run_process(
    process: Process,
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
                await process.run(heartbeat=notifier.ping)
            except AudioStalledError as stall:
                # The device is gone, and a restart re-opens it. Report failure
                # so the service manager restarts the service.
                journal.write(entries.AudioStalled(detail=str(stall)))
                reason = "audio_stalled"
                return 1
            finally:
                # Before the teardown rather than after it: stopping the sinks
                # can take longer than the watchdog deadline, and until the
                # manager is told this is a shutdown it reads the silence as a
                # hung loop and kills the process.
                notifier.stopping()
    finally:
        journal.write(entries.SessionStopped(reason=reason))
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
        await stack.enter_async_context(recorder)
    await stack.enter_async_context(collection)


if __name__ == "__main__":
    sys.exit(main())
