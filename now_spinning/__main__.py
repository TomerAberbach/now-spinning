from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import traceback
from collections.abc import Callable, Coroutine, Iterable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, aclosing
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn, TypeVar

from pydantic import ValidationError

from . import __version__, journal
from .args import (
    BackUp,
    ConfiguredArgs,
    DurationsReport,
    Init,
    NextScreen,
    PanelTest,
    QueueScreen,
    Record,
    Renew,
    ReplayRun,
    Restore,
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
from .backup import SUFFIX, Backup, back_up, backup_name, restore, unpacked
from .clock import utc_now
from .collection import build_collection, durations_report
from .collection.live import LiveCollection
from .collection.places import PlaceLocator
from .config import Config, EinkConfig, WrongSecret, load_config
from .control import (
    ControlClient,
    ControlServer,
    NoJournal,
    NotListening,
    QueueReply,
    RecordingReply,
    RequestNotUnderstood,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
    is_listening,
)
from .files import replace_durably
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
from .panel_pattern import PanelPattern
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
from .thread import unfinished_jobs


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
    try:
        return _run_command(args, config)
    except WrongSecret as error:
        print(f"A key is wrong: {error}", file=sys.stderr)
        return os.EX_CONFIG


def _run_command(args: ConfiguredArgs, config: Config) -> int:
    control_socket = config.control_socket
    control = ControlClient(control_socket)
    match args:
        case Web(config_path=config_path):
            return _web(config, config_path)
        case DurationsReport(verbose=verbose):
            return _durations_report(config, verbose)
        case Record(record_s=record_s):
            return _asked(control_socket, _record(control, record_s))
        case Snapshot(journal=journal_name):
            return _snapshot(_asked(control_socket, control.snapshot()), journal_name)
        case Watch():
            return _watch(control_socket, control)
        case Renew(renewable=renewable):
            return _renewing(_asked(control_socket, control.renew(renewable)))
        case NextScreen():
            return _screen_shown(_asked(control_socket, control.next_screen()))
        case SetScreen(slot=slot):
            return _screen_shown(_asked(control_socket, control.set_screen(slot)))
        case QueueScreen(slot=slot):
            return _queue_answered(_asked(control_socket, control.queue_screen(slot)))
        case UnqueueScreen():
            return _queue_answered(_asked(control_socket, control.unqueue_screen()))
        case PanelTest(pattern=pattern, driver=driver):
            return _test_panel(config.eink, pattern, driver)
        case BackUp(destination=destination, config_path=config_path):
            return _back_up(config, Path(config_path), destination)
        case Restore(backup_path=backup_path, config_path=config_path):
            return _restore(config, Path(config_path), backup_path)
        case Run() as run:
            return _run(run, config)


def _run(run: Run, config: Config) -> int:
    jobs_before = unfinished_jobs()

    def job_left_hung() -> bool:
        return bool(unfinished_jobs() - jobs_before)

    try:
        status = asyncio.run(_main(run, config))
    except Exception:
        if job_left_hung():
            _exit_past_exit_handlers(1, report=traceback.print_exc)
        raise
    if job_left_hung():
        _exit_past_exit_handlers(status)
    return status


def _exit_past_exit_handlers(
    status: int, *, report: Callable[[], None] = lambda: None
) -> NoReturn:
    """Exits without the exit handlers, which can wait on what a job hangs in:
    sounddevice's stops the stream of a device that stopped answering."""
    try:
        report()
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(status)


def _init(config_path: Path) -> int:
    written = write_starting_files(config_path)
    for path in written:
        print(f"Wrote {path}")
    if not written:
        print(f"Nothing to write: {config_path.parent} already has both files")
        return 0
    print(
        "Fill in .env (ACRCLOUD_* and DISCOGS_TOKEN) and edit the config, "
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


def _test_panel(config: EinkConfig, pattern: PanelPattern, driver: str | None) -> int:
    # The driver's failures are journal entries, which only the log shows here.
    _configure_logging(verbose=False)
    try:
        from .notify.eink.selftest import selftest

        return selftest(
            config if driver is None else config.model_copy(update={"driver": driver}),
            pattern,
        )
    except ModuleNotFoundError as error:
        print(
            f'The panel needs the eink extra ({error}). Install "now-spinning[eink]"',
            file=sys.stderr,
        )
        return os.EX_CONFIG


def _durations_report(config: Config, verbose: bool) -> int:
    _configure_logging(verbose)
    print(
        asyncio.run(durations_report(config.discogs, config.cache_dir, config.secrets))
    )
    return 0


def _back_up(config: Config, config_path: Path, destination: Path | None) -> int:
    try:
        backup = back_up(config, config_path)
        if backup.is_empty:
            print(
                f"Nothing to back up: {config.history.dir} has no history",
                file=sys.stderr,
            )
            return 1
        packed = backup.packed()
        if destination is None:
            sys.stdout.buffer.write(packed)
            sys.stdout.flush()
            return 0
        backup_path = _backup_path(destination)
        replace_durably(backup_path, packed)
    except OSError as error:
        print(f"Not backed up: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {backup_path}, with {_months(backup)} of history")
    return 0


def _backup_path(destination: Path) -> Path:
    if destination.is_dir():
        return destination / backup_name(utc_now())
    if destination.name.endswith(SUFFIX) and destination.parent.is_dir():
        return destination
    # Likely a drive that is not mounted, so writing would leave the backup on
    # the disk it is meant to outlive.
    raise NotADirectoryError(
        f"{destination} is neither a directory nor a {SUFFIX} file in one"
    )


def _restore(config: Config, config_path: Path, backup_path: Path) -> int:
    # A running process holds the observed durations in memory, and would write
    # them over the restored ones.
    if asyncio.run(is_listening(config.control_socket)):
        print("Not restored: stop the service first", file=sys.stderr)
        return 1
    try:
        backup = unpacked(backup_path.read_bytes())
        replaced_config_path = restore(backup, config, config_path)
    except (OSError, ValueError) as error:
        print(f"Not restored: {_in_one_line(error)}", file=sys.stderr)
        return 1
    print(f"Restored {_months(backup)} of history and {config_path}")
    if replaced_config_path is not None:
        print(f"The config that was there is now {replaced_config_path}")
    return 0


def _months(backup: Backup) -> str:
    count = len(backup.months)
    return f"{count} month{'' if count == 1 else 's'}"


async def _record(control: ControlClient, record_s: float) -> int:
    async with aclosing(control.record(record_s)) as replies:
        async for reply in replies:
            if (status := _report(reply)) is not None:
                return status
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


def _snapshot(
    reply: JournalSnapshot | NoJournal | int, journal_name: str | None
) -> int:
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


def _watch(control_socket: Path, control: ControlClient) -> int:
    try:
        return _asked(control_socket, _print_live_states(control))
    except KeyboardInterrupt:
        return 0


async def _print_live_states(control: ControlClient) -> int:
    async with aclosing(control.watch()) as live_states:
        async for live_state in live_states:
            try:
                print(json.dumps(live_state), flush=True)
            except BrokenPipeError:
                # Python flushes stdout again at exit, which would raise again.
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
                break
    return 0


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


_Answer = TypeVar("_Answer")


def _asked(control_socket: Path, asking: Coroutine[Any, Any, _Answer]) -> _Answer | int:
    """What ``asking`` the running process answers, or the exit status of a
    request it never answered."""
    try:
        return asyncio.run(asking)
    except NotListening as error:
        print(
            f"Nothing is taking requests at {control_socket} ({error}). "
            "Is the service running?",
            file=sys.stderr,
        )
        return 1
    except RequestNotUnderstood as error:
        print(f"The process did not understand the request: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"The connection to the process broke ({error})", file=sys.stderr)
        return 1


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
    renewals = Renewals(
        _renewals(config, collection, locator), live_observer.show_renewals
    )
    await _run_process(
        process,
        notifier,
        (
            collection,
            # Entered after the collection the sinks read and before the process,
            # so what the process reports while stopping still reaches them.
            event_dispatcher,
            live_observer,
            renewals,
            # The recorder exits first, so a recording cut short is saved while its
            # client is still connected to hear so.
            ControlServer(
                config.control_socket,
                recorder,
                live_observer,
                renewals,
                screens=eink_sink,
            ),
            recorder,
        ),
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
        keep=config.journal.max_journals,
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
    lifetimes: Iterable[AbstractAsyncContextManager[object]],
) -> None:
    """Enters ``lifetimes`` in order, and exits them in reverse."""
    async with AsyncExitStack() as exit_stack:
        for lifetime in lifetimes:
            await exit_stack.enter_async_context(lifetime)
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
