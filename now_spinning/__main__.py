from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import Callable
from contextlib import AsyncExitStack, aclosing
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from . import __version__, journal
from .args import (
    DurationsReport,
    Init,
    NextScreen,
    QueueScreen,
    Record,
    Renew,
    ReplayRun,
    Run,
    RunSource,
    ServiceUnit,
    SetScreen,
    Snapshot,
    UnqueueScreen,
    Watch,
    Web,
    WebUnit,
    parse_args,
)
from .audio import live_source, replay_source
from .audio.recorder import (
    Recorder,
    RecordingFailed,
    RecordingRefused,
    RecordingSaved,
    RecordingStarted,
)
from .audio.source import AudioSource, AudioStalledError
from .clock import utc_now
from .collection import build_collection, durations_report
from .collection.collection import Collection
from .collection.live import LiveCollection
from .collection.places import PlaceLocator
from .config import Config, load_config
from .control import (
    ControlServer,
    NoJournal,
    NotListening,
    QueueReply,
    RecordingReply,
    ScreenControl,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
    request_next_screen,
    request_queue_screen,
    request_recording,
    request_renewal,
    request_set_screen,
    request_snapshot,
    request_unqueue_screen,
    request_watch,
)
from .identify import build_identifier
from .identify.identification import Identifier
from .install import (
    NoInstall,
    how_to_run,
    service_unit,
    web_unit,
    write_starting_files,
)
from .journal import JournalSnapshot, entries
from .live_state import LiveObserver
from .notify import build_dispatcher, build_eink_sink, build_locator
from .notify.sinks import EventDispatcher
from .process import Process, StopRequest, build_album_session, build_turntable
from .renewal import (
    Renewable,
    Renewal,
    RenewalRefused,
    RenewalReply,
    Renewals,
    RenewalStarted,
)
from .service import ServiceNotifier, warn_if_clock_is_unset
from .stats.origins import making_companies


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    match args:
        case Init(config_path=config_path):
            return _init(Path(config_path))
        case ServiceUnit(config_path=config_path):
            return _printed_unit(service_unit, Path(config_path))
        case WebUnit(config_path=config_path):
            return _printed_unit(web_unit, Path(config_path))
        case _:
            pass
    try:
        config = load_config(args.config_path)
    except FileNotFoundError as error:
        # Not EX_CONFIG, which is never tried again: a config on a disk mounted
        # late is found by a later start.
        print(error, file=sys.stderr)
        return 1
    except ValueError as error:
        # Starting again would read the same configuration.
        print(f"The config is wrong: {_in_one_line(error)}", file=sys.stderr)
        return os.EX_CONFIG
    match args:
        case Web(config_path=config_path):
            return _web(config, config_path)
        case DurationsReport(verbose=verbose):
            return _durations_report(config, verbose)
        case Record(record_s=record_s):
            return _record(config.control_socket, record_s)
        case Snapshot(journal=journal_name):
            return _snapshot(config.control_socket, journal_name)
        case Watch():
            return _watch(config.control_socket)
        case Renew(renewable=renewable):
            return _renewing(
                _asked(
                    config.control_socket, lambda path: request_renewal(path, renewable)
                )
            )
        case NextScreen():
            return _screen_shown(_asked(config.control_socket, request_next_screen))
        case SetScreen(slot=slot):
            return _screen_shown(
                _asked(
                    config.control_socket, lambda path: request_set_screen(path, slot)
                )
            )
        case QueueScreen(slot=slot):
            return _queue_answered(
                _asked(
                    config.control_socket, lambda path: request_queue_screen(path, slot)
                )
            )
        case UnqueueScreen():
            return _queue_answered(
                _asked(config.control_socket, request_unqueue_screen)
            )
        case Run() as run:
            return asyncio.run(_main(run, config))


def _init(config_path: Path) -> int:
    written = write_starting_files(config_path)
    for path in written:
        print(f"Wrote {path}")
    if not written:
        print(f"Nothing to write: {config_path.parent} already has both files")
        return 0
    print(
        "Fill in .env (ACR_* and DISCOGS_TOKEN) and edit the config, "
        f"then run: {how_to_run(config_path)}"
    )
    return 0


def _printed_unit(unit_for: Callable[[Path], str], config_path: Path) -> int:
    try:
        unit = unit_for(config_path)
    except NoInstall as error:
        print(
            f"{error}. Run: now-spinning init --config {config_path}",
            file=sys.stderr,
        )
        return 1
    print(unit)
    return 0


def _in_one_line(error: Exception) -> str:
    if not isinstance(error, ValidationError):
        return str(error)
    return "; ".join(
        ": ".join((".".join(map(str, fault["loc"])), fault["msg"])).removeprefix(": ")
        for fault in error.errors()
    )


def _web(config: Config, config_path: str) -> int:
    _configure_logging(verbose=False)
    if not config.web.enabled:
        print(f"[web] is off in {config_path}", file=sys.stderr)
        return os.EX_CONFIG
    try:
        from .web.server import serve
    except ModuleNotFoundError as error:
        print(
            f'The web app needs the web extra ({error}). Install "now-spinning[web]"',
            file=sys.stderr,
        )
        return os.EX_CONFIG
    return 0 if serve(config) else 1


def _durations_report(config: Config, verbose: bool) -> int:
    _configure_logging(verbose)
    print(
        asyncio.run(durations_report(config.discogs, config.cache_dir, config.secrets))
    )
    return 0


def _record(control_socket: Path, record_s: float) -> int:
    try:
        for reply in request_recording(control_socket, record_s):
            if (status := _report(reply)) is not None:
                return status
    except NotListening as error:
        return _unanswered(control_socket, error)
    except (OSError, ValueError) as error:
        print(f"The connection to the process broke ({error})", file=sys.stderr)
        return 1
    print(
        "The process closed the connection before the recording was saved",
        file=sys.stderr,
    )
    return 1


def _report(reply: RecordingReply) -> int | None:
    """Returns the exit status the reply ends the command with, or None while
    the recording runs."""
    match reply:
        case RecordingStarted(path=path, record_s=record_s):
            print(
                f"Recording {record_s:g} s to {path}, renamed with its journal",
                file=sys.stderr,
            )
            return None
        case RecordingSaved(path=path):
            print(path)
            return 0
        case RecordingFailed(detail=detail):
            print(f"Recording failed: {detail}", file=sys.stderr)
            return 1
        case RecordingRefused(detail=detail):
            print(f"Recording refused: {detail}", file=sys.stderr)
            return 1


def _unanswered(control_socket: Path, error: NotListening) -> int:
    print(
        f"Nothing is taking requests at {control_socket} ({error}). "
        "Is the service running?",
        file=sys.stderr,
    )
    return 1


def _snapshot(control_socket: Path, journal_name: str | None) -> int:
    reply = _asked(control_socket, request_snapshot)
    if isinstance(reply, int):
        return reply
    if isinstance(reply, NoJournal):
        print("The process writes no journal files", file=sys.stderr)
        return 1
    if journal_name is not None and reply.path.name != journal_name:
        print(
            f"The open journal is {reply.path.name}, not {journal_name}",
            file=sys.stderr,
        )
        return 1
    for line in reply.lines:
        print(line)
    return 0


def _watch(control_socket: Path) -> int:
    try:
        for live_state in request_watch(control_socket):
            try:
                print(json.dumps(live_state), flush=True)
            except BrokenPipeError:
                # Python flushes stdout again at exit, which would raise again.
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
                break
    except KeyboardInterrupt:
        pass
    except NotListening as error:
        return _unanswered(control_socket, error)
    except (OSError, ValueError) as error:
        return _broken(error)
    return 0


def _broken(error: Exception) -> int:
    print(f"The connection to the process broke ({error})", file=sys.stderr)
    return 1


def _renewing(reply: RenewalReply | int) -> int:
    if isinstance(reply, int):
        return reply
    match reply:
        case RenewalStarted(renewable=renewable):
            print(f"Renewing {renewable}")
            return 0
        case RenewalRefused(detail=detail):
            print(f"Not renewed: {detail}", file=sys.stderr)
            return 1


def _screen_shown(reply: ScreenReply | int) -> int:
    if isinstance(reply, int):
        return reply
    match reply:
        case ScreenShown(screen=screen):
            print(f"Showing the {screen} screen")
            return 0
        case ScreenRefused(detail=detail):
            print(f"No screen shown: {detail}", file=sys.stderr)
            return 1


_Reply = TypeVar(
    "_Reply", JournalSnapshot | NoJournal, ScreenReply, QueueReply, RenewalReply
)


def _queue_answered(reply: QueueReply | int) -> int:
    if isinstance(reply, int):
        return reply
    match reply:
        case ScreenQueued(slot=slot, replaced=None):
            print(f"Queued the {slot} screen")
        case ScreenQueued(slot=slot, replaced=replaced):
            print(f"Queued the {slot} screen in place of {replaced}")
        case ScreenUnqueued(slot=None):
            print("No screen was queued")
        case ScreenUnqueued(slot=slot):
            print(f"Dropped the queued {slot} screen")
        case ScreenRefused(detail=detail):
            print(f"The queue is unchanged: {detail}", file=sys.stderr)
            return 1
    return 0


def _asked(control_socket: Path, request: Callable[[Path], _Reply]) -> _Reply | int:
    """The running process's one reply to ``request``, or the exit status of
    a request it never answered."""
    try:
        return request(control_socket)
    except NotListening as error:
        return _unanswered(control_socket, error)
    except (OSError, ValueError) as error:
        return _broken(error)


async def _main(run: Run, config: Config) -> int:
    _configure_logging(run.verbose)
    started_at = utc_now()
    _open_journal(config, started_at)
    try:
        await _start_and_run(run, config)
    except AudioStalledError:
        journal.stop("audio_stalled")
        return 1
    except Exception as error:
        journal.stop("crashed", error=repr(error))
        raise
    except BaseException:
        journal.stop("interrupted")
        raise
    journal.stop("stopped")
    return 0


async def _start_and_run(run: Run, config: Config) -> None:
    warn_if_clock_is_unset(run.config_path)
    notifier = ServiceNotifier()
    stop_request = StopRequest()
    # Installed before the fetch, which can take minutes on a cold cache, so a
    # stop during it is journaled and closes the journal like any other, and a
    # SIGHUP during it does not end the process.
    _install_stop_handlers(notifier, stop_request)
    fetch_request = _install_fetch_handler()
    # Before the fetch, so missing secrets fail the start in seconds.
    async with aclosing(
        build_identifier(config.identify, config.secrets)
    ) as identifier:
        await _fetch_and_run(
            run, config, notifier, stop_request, fetch_request, identifier
        )


async def _fetch_and_run(
    run: Run,
    config: Config,
    notifier: ServiceNotifier,
    stop_request: StopRequest,
    fetch_request: _FullFetchRequest,
    identifier: Identifier,
) -> None:
    async with notifier.starting_slowly():
        built = await stop_request.unless_requested(
            build_collection(
                config.discogs,
                config.musicbrainz,
                config.cache_dir,
                config.secrets,
            )
        )
    if built is None:
        return
    collection, contact_source = built
    fetch_request.attach(collection.request_full_fetch)

    locator = build_locator(config, contact_source)
    live_observer = LiveObserver()
    eink_sink = build_eink_sink(config, collection, locator, live_observer)
    event_dispatcher = build_dispatcher(
        config, collection, locator, live_observer, eink_sink=eink_sink
    )
    source, recorder = _audio_source(run.source, config)
    album_session = build_album_session(
        config,
        build_turntable(config, source),
        collection,
        identifier,
        event_dispatcher,
    )
    process = Process(
        source,
        album_session,
        block_ms=config.audio.block_ms,
        stop_request=stop_request,
    )
    await _run_process(
        process,
        notifier,
        collection,
        event_dispatcher,
        recorder,
        config.control_socket,
        eink_sink,
        live_observer,
        Renewals(_renewals(config, collection, locator), live_observer.show_renewals),
    )


def _renewals(
    config: Config, collection: LiveCollection, locator: PlaceLocator | None
) -> dict[Renewable, Renewal]:
    renewals: dict[Renewable, Renewal] = {Renewable.COLLECTION: collection.fetch_again}
    if config.musicbrainz.enabled:
        renewals[Renewable.WORKS] = collection.learn_again
    if locator is not None:
        renewals[Renewable.PLACES] = lambda report: locator.look_up_again(
            (
                company
                for release in collection.releases
                for company in making_companies(release)
            ),
            report,
        )
    return renewals


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _open_journal(config: Config, started_at: datetime) -> None:
    if not config.journal.enabled:
        journal.configure()
        return
    journal.start(
        config.journal.dir,
        started_at,
        keep=config.journal.max_sessions,
        version=__version__,
        config=config.dump(),
        sync_every_s=_JOURNAL_SYNC_EVERY_S,
    )


_JOURNAL_SYNC_EVERY_S = 5.0
"""The Pi loses power when its plug is pulled, and the entries since the last
sync go with it."""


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


def _install_fetch_handler() -> _FullFetchRequest:
    fetch_request = _FullFetchRequest()

    def _handle_fetch_signal(signum: int) -> None:
        journal.write(entries.CollectionFetchRequested(signum=signum))
        fetch_request.request()

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGHUP, _handle_fetch_signal, signal.SIGHUP)
    return fetch_request


class _FullFetchRequest:
    """A full fetch asked for at any point in a process's life. One asked for
    before the collection is built goes to it once it is."""

    def __init__(self) -> None:
        self._requested = False
        self._request_full_fetch: Callable[[], None] | None = None

    def request(self) -> None:
        self._requested = True
        if self._request_full_fetch is not None:
            self._request_full_fetch()

    def attach(self, request_full_fetch: Callable[[], None]) -> None:
        self._request_full_fetch = request_full_fetch
        if self._requested:
            request_full_fetch()


def _audio_source(
    run_source: RunSource, config: Config
) -> tuple[AudioSource, Recorder]:
    if isinstance(run_source, ReplayRun):
        return replay_source(run_source.path, loop=run_source.loop)
    return live_source(config.audio)


async def _run_process(
    process: Process,
    notifier: ServiceNotifier,
    collection: Collection,
    event_dispatcher: EventDispatcher,
    recorder: Recorder,
    control_socket: Path,
    screens: ScreenControl | None,
    live_observer: LiveObserver,
    renewals: Renewals,
) -> None:
    async with AsyncExitStack() as exit_stack:
        await exit_stack.enter_async_context(collection)
        # Entered after the collection the sinks read and before the process,
        # so what the process reports while stopping still reaches them.
        await exit_stack.enter_async_context(event_dispatcher)
        await exit_stack.enter_async_context(live_observer)
        await exit_stack.enter_async_context(renewals)
        # The recorder exits first, so a recording cut short is saved while its
        # client is still connected to hear so.
        await exit_stack.enter_async_context(
            ControlServer(
                control_socket, recorder, live_observer, renewals, screens=screens
            )
        )
        await exit_stack.enter_async_context(recorder)
        notifier.ready()
        try:
            await process.run(heartbeat=notifier.ping)
        except AudioStalledError as error:
            journal.write(entries.AudioStalled(detail=str(error)))
            raise
        finally:
            # Before the teardown, because stopping the sinks can outlast the
            # watchdog deadline, and the manager kills a process that goes
            # quiet without saying it is shutting down.
            notifier.stopping()


if __name__ == "__main__":
    sys.exit(main())
