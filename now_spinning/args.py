from __future__ import annotations

import argparse
from dataclasses import dataclass

from .config import DEFAULT_CONFIG_NAME
from .idle_slot import IdleSlot
from .renewal import Renewable


@dataclass(frozen=True)
class Run:
    source: RunSource
    config_path: str = DEFAULT_CONFIG_NAME
    verbose: bool = False


@dataclass(frozen=True)
class Init:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class ServiceUnit:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Web:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class WebUnit:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class DurationsReport:
    config_path: str = DEFAULT_CONFIG_NAME
    verbose: bool = False


@dataclass(frozen=True)
class Record:
    record_s: float
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Snapshot:
    journal: str | None = None
    """The name the open journal must have, or None for any."""
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Watch:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Renew:
    renewable: Renewable
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class NextScreen:
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class SetScreen:
    slot: IdleSlot
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class QueueScreen:
    slot: IdleSlot
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class UnqueueScreen:
    config_path: str = DEFAULT_CONFIG_NAME


Args = (
    Run
    | Init
    | ServiceUnit
    | Web
    | WebUnit
    | DurationsReport
    | Record
    | Snapshot
    | Watch
    | Renew
    | NextScreen
    | SetScreen
    | QueueScreen
    | UnqueueScreen
)


def parse_args(argv: list[str] | None = None) -> Args:
    parser = _parser()
    return _args_of(parser, parser.parse_args(argv))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="now-spinning")
    _add_shared_arguments(parser, subcommand=False)
    parser.add_argument(
        "--replay",
        metavar="PATH",
        help="Replay a recorded WAV instead of reading the device",
    )
    parser.add_argument(
        "--loop", action="store_true", help="Loop the replayed WAV (with --replay)"
    )

    subparsers = parser.add_subparsers(dest="command")
    # A subcommand's namespace is copied over the outer one, so any default
    # but SUPPRESS would overwrite a --config or -v given before the
    # subcommand.
    _add_config_argument(
        subparsers.add_parser(
            "init", help="Write a starting config file and .env, then exit"
        ),
        subcommand=True,
    )
    _add_config_argument(
        subparsers.add_parser(
            "service-unit",
            help="Print a systemd unit that runs this install, then exit",
        ),
        subcommand=True,
    )
    _add_config_argument(
        subparsers.add_parser(
            "web", help="Serve the web app to this machine's network"
        ),
        subcommand=True,
    )
    _add_config_argument(
        subparsers.add_parser(
            "web-unit",
            help="Print a systemd unit that serves this install's web app, then exit",
        ),
        subcommand=True,
    )
    _add_shared_arguments(
        subparsers.add_parser(
            "durations-report",
            help="Print observed track durations that are missing from or "
            "contradict Discogs, then exit",
        ),
        subcommand=True,
    )

    record = subparsers.add_parser(
        "record",
        help="Ask the running process to save the audio to a WAV beside its "
        "journal, wait until it is saved, then print its path",
    )
    record.add_argument("seconds", type=float, help="How long to record")
    _add_config_argument(record, subcommand=True)

    snapshot = subparsers.add_parser(
        "snapshot",
        help="Print the running process's open journal, with the entries it "
        "holds until what is playing is settled, then exit",
    )
    snapshot.add_argument(
        "journal",
        nargs="?",
        help="Print nothing and fail unless the open journal has this name",
    )
    _add_config_argument(snapshot, subcommand=True)

    _add_config_argument(
        subparsers.add_parser(
            "next-screen",
            help="Ask the running process to show the panel's next idle screen "
            "now, then print which it showed",
        ),
        subcommand=True,
    )

    _add_config_argument(
        subparsers.add_parser(
            "watch",
            help="Print the running process's live state as it changes, a line of "
            "JSON each",
        ),
        subcommand=True,
    )

    renew = subparsers.add_parser(
        "renew",
        help="Ask the running process to fill a cache again from its source",
    )
    renew.add_argument(
        "name",
        choices=[renewable.value for renewable in Renewable],
        help="The cache",
    )
    _add_config_argument(renew, subcommand=True)

    set_screen = subparsers.add_parser(
        "set-screen",
        help="Ask the running process to show one idle screen now, then go on "
        "with the rotation from it",
    )
    _add_slot_argument(set_screen)
    _add_config_argument(set_screen, subcommand=True)

    queue_screen = subparsers.add_parser(
        "queue-screen",
        help="Ask the running process to show one idle screen at the rotation's "
        "next move, in place of any queued before it",
    )
    _add_slot_argument(queue_screen)
    _add_config_argument(queue_screen, subcommand=True)

    _add_config_argument(
        subparsers.add_parser(
            "unqueue-screen",
            help="Ask the running process to drop the queued idle screen",
        ),
        subcommand=True,
    )
    return parser


def _add_slot_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "name", choices=[slot.value for slot in IdleSlot], help="The screen"
    )


def _args_of(parser: argparse.ArgumentParser, namespace: argparse.Namespace) -> Args:
    if namespace.command is None:
        return Run(
            _run_source(parser, namespace),
            config_path=namespace.config,
            verbose=namespace.verbose,
        )
    _reject_run_flags(parser, namespace)
    config_path: str = namespace.config
    if namespace.command == "durations-report":
        return DurationsReport(config_path, verbose=namespace.verbose)
    if namespace.verbose:
        parser.error(
            f"-v applies to a run or durations-report, not to {namespace.command}"
        )
    match namespace.command:
        case "init":
            return Init(config_path)
        case "service-unit":
            return ServiceUnit(config_path)
        case "web":
            return Web(config_path)
        case "web-unit":
            return WebUnit(config_path)
        case "record":
            return Record(namespace.seconds, config_path=config_path)
        case "watch":
            return Watch(config_path)
        case "renew":
            return Renew(Renewable(namespace.name), config_path=config_path)
        case "next-screen":
            return NextScreen(config_path)
        case "set-screen":
            return SetScreen(IdleSlot(namespace.name), config_path=config_path)
        case "queue-screen":
            return QueueScreen(IdleSlot(namespace.name), config_path=config_path)
        case "unqueue-screen":
            return UnqueueScreen(config_path)
        case _:
            return Snapshot(namespace.journal, config_path=config_path)


@dataclass(frozen=True)
class LiveRun: ...


@dataclass(frozen=True)
class ReplayRun:
    path: str
    loop: bool = False


RunSource = LiveRun | ReplayRun


def _add_shared_arguments(parser: argparse.ArgumentParser, *, subcommand: bool) -> None:
    """The arguments a run and durations-report take, in either position."""
    _add_config_argument(parser, subcommand=subcommand)
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS if subcommand else False,
        help="Enable debug logging",
    )


def _add_config_argument(parser: argparse.ArgumentParser, *, subcommand: bool) -> None:
    parser.add_argument(
        "-c",
        "--config",
        default=argparse.SUPPRESS if subcommand else DEFAULT_CONFIG_NAME,
        help=f"Path to the config file (default: {DEFAULT_CONFIG_NAME})",
    )


def _reject_run_flags(
    parser: argparse.ArgumentParser, namespace: argparse.Namespace
) -> None:
    flags = [
        flag
        for flag, value in (
            ("--replay", namespace.replay),
            ("--loop", namespace.loop),
        )
        if value
    ]
    if flags:
        parser.error(f"{', '.join(flags)} applies to a run, not to {namespace.command}")


def _run_source(
    parser: argparse.ArgumentParser, namespace: argparse.Namespace
) -> RunSource:
    if namespace.replay is None:
        if namespace.loop:
            parser.error("--loop only applies to --replay")
        return LiveRun()
    return ReplayRun(namespace.replay, loop=namespace.loop)
