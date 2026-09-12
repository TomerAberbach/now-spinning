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
from .args import Command, LiveRun, ReplayRun, Run, RunSource, parse_args
from .audio.source import AudioSource, AudioStalledError
from .collection.cache import JsonReleaseCache, load_or_fetch_collection
from .collection.collection import Collection
from .collection.discogs import DiscogsSource
from .collection.durations import DurationCache, build_report, format_report
from .collection.geocode import NominatimGeocoder
from .collection.live import LiveCollection
from .collection.places import Place, PlaceCache
from .collection.source import AsPublished
from .config import DEFAULT_CONFIG_NAME, Config, load_config
from .identify.acrcloud import AcrCloudIdentifier
from .identify.identification import Identifier
from .install import service_unit, write_starting_files
from .journal import entries
from .notify.endings import EndingEnricher
from .notify.fact_finder import CollectionFactFinder, FactFinder, PlaceLocator
from .notify.history import HistorySink
from .notify.recommender import HistoryRecommender, Recommender
from .notify.sinks import EventDispatcher, EventSink
from .notify.webhook import WebhookSink
from .process import (
    Process,
    StopRequest,
    build_album_session,
    build_turntable,
    utc_now,
)
from .service import ServiceNotifier, warn_if_clock_is_unset

if TYPE_CHECKING:
    from .audio.wav import WavWriter


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if isinstance(args, Command):
        return _run_command(args)
    return asyncio.run(_main(args))


def _run_command(args: Command) -> int:
    config_path = Path(args.config_path)
    if args.name == "init":
        return _init(config_path)
    if args.name == "durations-report":
        _configure_logging(args.verbose)
        print(asyncio.run(_durations_report(load_config(args.config_path))))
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


async def _main(run: Run) -> int:
    _configure_logging(run.verbose)
    started_at = datetime.now(UTC)
    config = load_config(run.config_path)
    _open_journal(config, run, started_at)
    warn_if_clock_is_unset(run.config_path)

    notifier = ServiceNotifier()
    stop_request = StopRequest()
    # Installed before the fetch, which can take minutes on a cold cache, so a
    # stop during it is journaled and closes the journal like any other.
    _install_stop_handlers(notifier, stop_request)
    source, release_cache = _discogs(config)
    async with notifier.starting_slowly():
        collection = await stop_request.unless_requested(
            _build_collection(config, source, release_cache)
        )
    if collection is None:
        _close_journal(reason="stopped")
        return 0
    _install_fetch_handler(collection)

    identifier = _build_identifier(config)
    event_dispatcher = EventDispatcher(
        _build_sinks(config),
        enricher=EndingEnricher(
            fact_finder=_build_fact_finder(config, collection, source),
            recommender=_build_recommender(config, collection),
            history_dir=config.history.dir if config.history.enabled else None,
        ),
    )
    source, wav_writer = _build_audio_source(run.source, config)
    analysis_stack = build_album_session(
        config,
        build_turntable(config, source),
        collection,
        identifier,
        event_dispatcher,
    )
    process = Process(
        source, analysis_stack.album_session, block_ms=config.audio.block_ms
    )
    stop_request.attach(process)
    return await _run_process(
        process, notifier, identifier, wav_writer, collection, event_dispatcher
    )


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _open_journal(config: Config, run: Run, started_at: datetime) -> None:
    if not config.journal.enabled:
        journal.configure()
        return
    journal.start(
        config.journal.dir,
        started_at,
        keep=config.journal.max_sessions,
        version=__version__,
        config=config.snapshot(),
        wav=run.source.wav_path if isinstance(run.source, LiveRun) else None,
    )


async def _durations_report(config: Config) -> str:
    duration_cache = DurationCache(config.discogs.durations_cache_path)
    return format_report(build_report(await _fetch_collection(config), duration_cache))


async def _build_collection(
    config: Config, source: DiscogsSource, release_cache: JsonReleaseCache
) -> Collection:
    releases = await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.discogs.cache_ttl_hours
    )
    return LiveCollection(
        releases,
        source=source,
        release_cache=release_cache,
        duration_cache=DurationCache(config.discogs.durations_cache_path),
        config=config.discogs,
        wall_clock=utc_now,
        cache_age_s=release_cache.age_s(),
    )


async def _fetch_collection(config: Config) -> AsPublished:
    source, release_cache = _discogs(config)
    return await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.discogs.cache_ttl_hours
    )


def _discogs(config: Config) -> tuple[DiscogsSource, JsonReleaseCache]:
    return (
        DiscogsSource(config.discogs, config.secrets.discogs_token),
        JsonReleaseCache(config.discogs.cache_path, config.discogs.usernames),
    )


def _build_identifier(config: Config) -> Identifier:
    return AcrCloudIdentifier(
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


def _build_fact_finder(
    config: Config, collection: Collection, contact_source: DiscogsSource
) -> FactFinder | None:
    """``contact_source`` is the collection's own source, so a company page
    fetched for a fact is paced with the fetch pass under the same token."""
    if not config.facts.enabled:
        return None
    location = config.facts.location
    locator = (
        None
        if location is None
        else PlaceLocator(
            Place(*location),
            PlaceCache.read(config.facts.places_cache),
            contact_source=contact_source,
            geocoder=NominatimGeocoder(),
        )
    )
    return CollectionFactFinder(
        collection,
        locator=locator,
        history_dir=config.history.dir if config.history.enabled else None,
    )


def _build_audio_source(
    run_source: RunSource, config: Config
) -> tuple[AudioSource, WavWriter | None]:
    if isinstance(run_source, ReplayRun):
        from .audio.wav import WavAudioSource

        return WavAudioSource(run_source.path, loop=run_source.loop), None
    from .audio.device import DeviceAudioSource

    if run_source.wav_path is not None:
        from .audio.wav import WavWriter

        wav_writer = WavWriter(
            run_source.wav_path, config.audio.sample_rate, config.audio.channels
        )
        return (
            DeviceAudioSource(config.audio, on_block=wav_writer.on_block),
            wav_writer,
        )
    return DeviceAudioSource(config.audio), None


def _install_stop_handlers(
    notifier: ServiceNotifier, stop_request: StopRequest
) -> None:
    def _handle_signal(signum: int) -> None:
        journal.write(entries.ProcessSignal(signum=signum))
        notifier.stopping()
        stop_request.request()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, _handle_signal, signum)


def _install_fetch_handler(collection: Collection) -> None:
    def _handle_fetch_signal(signum: int) -> None:
        journal.write(entries.CollectionFetchRequested(signum=signum))
        collection.request_full_fetch()

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGHUP, _handle_fetch_signal, signal.SIGHUP)


async def _run_process(
    process: Process,
    notifier: ServiceNotifier,
    identifier: Identifier,
    wav_writer: WavWriter | None,
    collection: Collection,
    event_dispatcher: EventDispatcher,
) -> int:
    try:
        async with AsyncExitStack() as exit_stack:
            exit_stack.push_async_callback(identifier.aclose)
            if wav_writer is not None:
                await exit_stack.enter_async_context(wav_writer)
            await exit_stack.enter_async_context(collection)
            # Entered after the collection the sinks read and before the
            # process, so what the process reports while stopping still
            # reaches them.
            await exit_stack.enter_async_context(event_dispatcher)
            notifier.ready()
            try:
                await process.run(heartbeat=notifier.ping)
            except AudioStalledError as error:
                journal.write(entries.AudioStalled(detail=str(error)))
                raise
            finally:
                # Before the teardown, because stopping the sinks can outlast
                # the watchdog deadline, and the manager kills a process that
                # goes quiet without saying it is shutting down.
                notifier.stopping()
    except AudioStalledError:
        _close_journal(reason="audio_stalled")
        return 1
    except Exception as error:
        _close_journal(reason="crashed", error=repr(error))
        raise
    except BaseException:
        _close_journal(reason="interrupted")
        raise
    _close_journal(reason="stopped")
    return 0


def _close_journal(*, reason: str, error: str | None = None) -> None:
    journal.write(entries.ProcessStopped(reason=reason, error=error))
    journal.close()


if __name__ == "__main__":
    sys.exit(main())
