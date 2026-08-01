"""Entry point: load config, wire components, run, handle signals."""

from __future__ import annotations

import argparse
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
from .audio.capture import AudioSource, AudioStalled
from .catalog.collection import Collection
from .catalog.discogs import load_or_fetch_collection
from .catalog.durations import (
    DurationCache,
    TimedCollection,
    build_report,
    format_report,
)
from .catalog.refresh import RefreshingCollection
from .config import Config, load_config
from .identify.acrcloud import AcrClient
from .journal import records
from .journal.segments import JournalSegmenter
from .notify.sinks import EventDispatcher, EventSink
from .notify.webhook import WebhookSink
from .orchestrator import Orchestrator
from .service import ServiceNotifier

if TYPE_CHECKING:
    from .audio.recorder import WavRecorder


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_main(argv))


async def _main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _configure_logging(args.verbose)
    started_at = datetime.now(UTC)
    config = load_config(args.config)
    journal_segmenter = _open_journal(config, args, started_at)
    _warn_if_clock_is_unset(args.config)

    # The raw Discogs view, before anything overlays it. The report compares
    # against this, and its type is what says so.
    fetched = load_or_fetch_collection(config.discogs, config.secrets.discogs_token)
    journal.write(records.CollectionLoaded(releases=len(fetched.releases)))

    durations = DurationCache(config.discogs.durations_cache_path)
    if args.durations_report:
        print(format_report(build_report(fetched.releases, durations)))
        return 0
    collection = TimedCollection(_kept_current(fetched, args, config), durations)

    acr = AcrClient(
        config.acr,
        config.secrets.acr_access_key,
        config.secrets.acr_access_secret,
    )
    event_dispatcher = EventDispatcher(_build_sinks(config))
    source, recorder = _build_audio_source(args, config)
    orchestrator = Orchestrator(
        config,
        source,
        collection,
        acr,
        event_dispatcher,
        segments=journal_segmenter,
    )

    notifier = ServiceNotifier()
    _install_signal_handlers(orchestrator, notifier, collection)
    return await _run_session(orchestrator, notifier, acr, recorder, collection)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="record_keeper")
    parser.add_argument(
        "-c", "--config", default="config.toml", help="Path to config.toml"
    )
    parser.add_argument(
        "--file", help="Replay a recorded WAV instead of capturing from the device"
    )
    parser.add_argument(
        "--loop", action="store_true", help="Loop the replay file (with --file)"
    )
    parser.add_argument(
        "--record",
        metavar="PATH",
        help="Also save the live capture to a WAV file (for offline replay/debugging)",
    )
    parser.add_argument(
        "--durations-report",
        action="store_true",
        help="Print observed track durations that are missing from or "
        "contradict Discogs, then exit",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )
    args = parser.parse_args(argv)
    if args.record and args.file:
        parser.error("--record only applies to live capture, not --file replay")
    return args


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # urllib3's DEBUG log prints full request URLs, including the Discogs
    # token query param. Hold it at INFO even in verbose mode.
    logging.getLogger("urllib3").setLevel(logging.INFO)


def _open_journal(
    config: Config, args: argparse.Namespace, started_at: datetime
) -> JournalSegmenter | None:
    """Start this run's journal (see docs/journal.md).

    Returns the segmenter that goes on splitting it, one file per record
    played, or None when no journal is open.

    Verbosity is ignored here, because ``-v`` controls only what reaches the
    terminal while the journal records everything.
    """
    if not config.journal.enabled or args.durations_report:
        journal.configure(None)
        return None
    segments = JournalSegmenter(
        config.journal.dir,
        keep=config.journal.keep_sessions,
        version=_version(),
        config=config.snapshot(),
        wav=args.record,
    )
    segments.start(started_at)
    return segments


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
    args: argparse.Namespace, config: Config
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


def _kept_current(
    collection: Collection, args: argparse.Namespace, config: Config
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
        collection, config.discogs, config.secrets.discogs_token
    )


def _install_signal_handlers(
    orchestrator: Orchestrator,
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
        orchestrator.stop()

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
    orchestrator: Orchestrator,
    notifier: ServiceNotifier,
    acr: AcrClient,
    recorder: WavRecorder | None,
    collection: Collection,
) -> int:
    """Start the background pieces, run until stopped, then tear everything down."""
    reason = "stopped"
    try:
        async with AsyncExitStack() as stack:
            stack.push_async_callback(acr.aclose)
            if recorder is not None:
                await recorder.start()
                stack.push_async_callback(recorder.stop)
            await stack.enter_async_context(collection)
            notifier.ready()
            try:
                await orchestrator.run(heartbeat=notifier.ping)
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


if __name__ == "__main__":
    sys.exit(main())
