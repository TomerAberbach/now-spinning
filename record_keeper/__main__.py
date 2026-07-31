"""Entry point: load config, wire components, run, handle signals."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING

from . import journal
from .audio.capture import AudioSource, AudioStalled
from .catalog.discogs import Collection, load_or_fetch_collection
from .catalog.durations import DurationCache, build_report, format_report
from .catalog.refresh import CollectionRefresher
from .config import Config, load_config
from .identify.acrcloud import AcrClient
from .journal import records
from .journal.segments import Segmenter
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
    segments = _open_journal(config, args, started_at)
    _warn_if_clock_is_unset(args.config)

    collection = load_or_fetch_collection(config.discogs, config.secrets.discogs_token)
    journal.write(records.CollectionLoaded(releases=len(collection.releases)))

    durations = DurationCache(config.discogs.durations_cache_path)
    if args.durations_report:
        # Compare against the raw Discogs view; overlay would fill the
        # blanks the report exists to surface.
        print(format_report(build_report(collection.releases, durations)))
        return 0
    collection.releases = durations.overlay(collection.releases)

    acr = AcrClient(
        config.acr,
        config.secrets.acr_access_key,
        config.secrets.acr_access_secret,
    )
    event_dispatcher = EventDispatcher(_build_sinks(config))
    source, recorder = _build_audio_source(args, config)
    refresher = _build_refresher(args, config, collection, durations)
    orchestrator = Orchestrator(
        config,
        source,
        collection,
        acr,
        event_dispatcher,
        durations=durations,
        refresher=refresher,
        segments=segments,
    )

    notifier = ServiceNotifier()
    _install_signal_handlers(orchestrator, notifier, refresher)
    return await _run_session(orchestrator, notifier, acr, recorder, refresher)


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
    # token query param; hold it at INFO even in verbose mode.
    logging.getLogger("urllib3").setLevel(logging.INFO)


def _open_journal(
    config: Config, args: argparse.Namespace, started_at: datetime
) -> Segmenter | None:
    """Start this run's journal (see docs/journal.md).

    Returns the segmenter that will go on splitting it, one file per record
    played, or None when nothing is being written to.

    Verbosity is not consulted: ``-v`` decides what reaches the terminal,
    while the journal always records everything.
    """
    if not config.journal.enabled or args.durations_report:
        journal.configure(None)
        return None
    segments = Segmenter(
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

    Every webhook carries an ``occurred_at`` read from the wall clock, and a
    Pi has no battery-backed one: booting without a network leaves it at
    whatever fake-hwclock restored, so the first events of a session can be
    stamped hours or years off. The config file's own timestamp is a lower
    bound on the present that needs no hardcoded date. The service unit orders
    itself after time-sync.target, so this catches the boots where that
    couldn't be honored.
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
    """Return the sinks the enabled features ask for.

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
    """Return (source, recorder); recorder is None unless --record is set."""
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


def _build_refresher(
    args: argparse.Namespace,
    config: Config,
    collection: Collection,
    durations: DurationCache,
) -> CollectionRefresher | None:
    """Return the collection refresher, or None when nothing can go stale.

    A replay is offline by definition, and its collection is whatever the
    example fixed; only a live session outlives its collection.
    """
    if args.file:
        return None
    return CollectionRefresher(
        collection, config.discogs, config.secrets.discogs_token, durations
    )


def _install_signal_handlers(
    orchestrator: Orchestrator,
    notifier: ServiceNotifier,
    refresher: CollectionRefresher | None,
) -> None:
    """Route the signals a service receives to the components that answer them.

    Handled on the loop rather than between bytecodes, so a signal cannot land
    in the middle of a step and leave half of one behind.
    """

    def _handle_signal(signum: int) -> None:
        journal.write(records.SessionSignal(signum=signum))
        # Before the teardown rather than after it: stopping the sinks can take
        # longer than the watchdog deadline, and until the manager is told this
        # is a shutdown it reads the silence as a wedged loop and kills us.
        notifier.stopping()
        orchestrator.stop()

    def _handle_refresh_signal(signum: int) -> None:
        journal.write(records.CollectionRefreshRequested(signum=signum))
        if refresher is not None:
            refresher.request_full_refresh()

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, _handle_signal, signum)
    # A full pass on demand: the way to pull a Discogs metadata edit through
    # without waiting out the TTL or restarting the service.
    loop.add_signal_handler(signal.SIGHUP, _handle_refresh_signal, signal.SIGHUP)


async def _run_session(
    orchestrator: Orchestrator,
    notifier: ServiceNotifier,
    acr: AcrClient,
    recorder: WavRecorder | None,
    refresher: CollectionRefresher | None,
) -> int:
    """Start the background pieces, run until stopped, then tear everything down."""
    if recorder is not None:
        await recorder.start()
    if refresher is not None:
        await refresher.start()
    notifier.ready()
    reason = "stopped"
    try:
        await orchestrator.run(heartbeat=notifier.ping)
    except AudioStalled as stall:
        # The device is gone; a restart re-opens it. Report failure so the
        # service manager does exactly that.
        journal.write(records.AudioStalled(detail=str(stall)))
        reason = "audio_stalled"
        return 1
    finally:
        notifier.stopping()
        if refresher is not None:
            await refresher.stop()
        if recorder is not None:
            await recorder.stop()
        await acr.aclose()
        journal.write(records.SessionStopped(reason=reason))
        journal.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
