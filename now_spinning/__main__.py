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
from .args import Command, Live, Replay, Session, Source, parse_args
from .audio.capture import AudioSource, AudioStalledError
from .collection.cache import JsonReleaseStore, load_or_fetch_collection
from .collection.collection import Collection
from .collection.discogs import DiscogsSource
from .collection.durations import DurationCache, build_report, format_report
from .collection.geocode import Nominatim
from .collection.live import LiveCollection
from .collection.places import Home, PlaceBook
from .collection.source import AsPublished
from .config import DEFAULT_CONFIG_NAME, Config, load_config
from .identify.acrcloud import AcrClient
from .identify.identification import Identifier
from .install import service_unit, write_starting_files
from .journal import entries
from .notify.endings import EndingEnricher
from .notify.facts import CollectionFactFinder, FactFinder, Locator
from .notify.history import HistorySink
from .notify.recommend import HistoryRecommender, Recommender
from .notify.sinks import EventDispatcher, EventSink
from .notify.webhook import WebhookSink
from .process import Process, build_album, build_machine, utc_now
from .service import ServiceNotifier, warn_if_clock_is_unset

if TYPE_CHECKING:
    from .audio.recorder import WavRecorder


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if isinstance(args, Command):
        return _run_command(args)
    return asyncio.run(_main(args))


def _run_command(args: Command) -> int:
    config_path = Path(args.config)
    if args.name == "init":
        return _init(config_path)
    if args.name == "durations-report":
        _configure_logging(args.verbose)
        print(asyncio.run(_durations_report(load_config(args.config))))
        return 0
    return _service_unit(config_path)


def _service_unit(config_path: Path) -> int:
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
    if config_path.name != DEFAULT_CONFIG_NAME:
        return f"now-spinning --config {config_path}"
    return f"cd {config_path.parent} && now-spinning"


async def _main(args: Session) -> int:
    _configure_logging(args.verbose)
    started_at = datetime.now(UTC)
    config = load_config(args.config)
    _open_journal(config, args, started_at)
    warn_if_clock_is_unset(args.config)

    notifier = ServiceNotifier()
    async with notifier.starting_slowly():
        collection = await _build_collection(config)

    identifier = _build_identifier(config)
    event_dispatcher = EventDispatcher(
        _build_sinks(config),
        enrich=EndingEnricher(
            fact_finder=_build_fact_finder(config, collection),
            recommender=_build_recommender(config, collection),
        ),
    )
    source, recorder = _build_audio_source(args.source, config)
    stack = build_album(
        config, build_machine(config, source), collection, identifier, event_dispatcher
    )
    process = Process(source, stack.album, block_ms=config.audio.block_ms)

    _install_signal_handlers(process, notifier, collection)
    return await _run_process(
        process, notifier, identifier, recorder, collection, event_dispatcher
    )


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _open_journal(config: Config, args: Session, started_at: datetime) -> None:
    if not config.journal.enabled:
        journal.configure()
        return
    journal.start(
        config.journal.dir,
        started_at,
        keep=config.journal.max_sessions,
        version=__version__,
        config=config.snapshot(),
        wav=args.source.record if isinstance(args.source, Live) else None,
    )


async def _durations_report(config: Config) -> str:
    durations = DurationCache(config.discogs.durations_cache_path)
    return format_report(build_report(await _fetch_collection(config), durations))


async def _build_collection(config: Config) -> Collection:
    source, store = _discogs(config)
    releases = await load_or_fetch_collection(
        source, store, ttl_hours=config.discogs.cache_ttl_hours
    )
    return LiveCollection(
        releases,
        source=source,
        store=store,
        durations=DurationCache(config.discogs.durations_cache_path),
        config=config.discogs,
        wall_clock=utc_now,
    )


async def _fetch_collection(config: Config) -> AsPublished:
    source, store = _discogs(config)
    return await load_or_fetch_collection(
        source, store, ttl_hours=config.discogs.cache_ttl_hours
    )


def _discogs(config: Config) -> tuple[DiscogsSource, JsonReleaseStore]:
    return (
        DiscogsSource(config.discogs, config.secrets.discogs_token),
        JsonReleaseStore(config.discogs.cache_path, config.discogs.usernames),
    )


def _build_identifier(config: Config) -> Identifier:
    return AcrClient(
        config.identify,
        config.secrets.acr_access_key,
        config.secrets.acr_access_secret,
        host=config.secrets.acr_host,
    )


def _build_sinks(config: Config) -> list[EventSink]:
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
    if not config.recommend.enabled:
        return None
    return HistoryRecommender(
        config.recommend, collection, history_dir=config.history.dir
    )


def _build_fact_finder(config: Config, collection: Collection) -> FactFinder | None:
    if not config.facts.enabled:
        return None
    location = config.facts.location
    locator = (
        None
        if location is None
        else Locator(
            Home(*location),
            PlaceBook.read(config.facts.places_cache),
            contacts=DiscogsSource(config.discogs, config.secrets.discogs_token),
            geocoder=Nominatim(),
        )
    )
    return CollectionFactFinder(
        collection,
        locator=locator,
        history_dir=config.history.dir if config.history.enabled else None,
    )


def _build_audio_source(
    source: Source, config: Config
) -> tuple[AudioSource, WavRecorder | None]:
    if isinstance(source, Replay):
        from .audio.source_file import FileSource

        return FileSource(source.file, loop=source.loop), None
    from .audio.capture import DeviceCapture

    if source.record is not None:
        from .audio.recorder import WavRecorder

        recorder = WavRecorder(
            source.record, config.audio.sample_rate, config.audio.channels
        )
        return DeviceCapture(config.audio, on_block=recorder.on_block), recorder
    return DeviceCapture(config.audio), None


def _install_signal_handlers(
    process: Process,
    notifier: ServiceNotifier,
    collection: Collection,
) -> None:

    def _handle_signal(signum: int) -> None:
        journal.write(entries.SessionSignal(signum=signum))
        notifier.stopping()
        process.stop()

    def _handle_fetch_signal(signum: int) -> None:
        journal.write(entries.CollectionFetchRequested(signum=signum))
        collection.request_full_fetch()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, _handle_signal, signum)
    loop.add_signal_handler(signal.SIGHUP, _handle_fetch_signal, signal.SIGHUP)


async def _run_process(
    process: Process,
    notifier: ServiceNotifier,
    identifier: Identifier,
    recorder: WavRecorder | None,
    collection: Collection,
    event_dispatcher: EventDispatcher,
) -> int:
    try:
        async with AsyncExitStack() as stack:
            stack.push_async_callback(identifier.aclose)
            if recorder is not None:
                await stack.enter_async_context(recorder)
            await stack.enter_async_context(collection)
            # Entered after the collection the sinks read and before the
            # process, so what the process reports while stopping still
            # reaches them.
            await stack.enter_async_context(event_dispatcher)
            notifier.ready()
            try:
                await process.run(heartbeat=notifier.ping)
            except AudioStalledError as stall:
                journal.write(entries.AudioStalled(detail=str(stall)))
                raise
            finally:
                # Before the teardown, because stopping the sinks can outlast
                # the watchdog deadline, and the manager kills a process that
                # goes quiet without saying it is shutting down.
                notifier.stopping()
    except AudioStalledError:
        _close_journal(reason="audio_stalled")
        return 1
    except BaseException:
        _close_journal(reason="stopped")
        raise
    _close_journal(reason="stopped")
    return 0


def _close_journal(*, reason: str) -> None:
    journal.write(entries.SessionStopped(reason=reason))
    journal.close()


if __name__ == "__main__":
    sys.exit(main())
