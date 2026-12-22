from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from . import __version__
from .config import DEFAULT_CONFIG_NAME
from .idle_slot import IdleSlot
from .panel_pattern import PanelPattern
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


@dataclass(frozen=True)
class PanelTest:
    pattern: PanelPattern = PanelPattern.FRAME
    driver: str | None = None
    """The panel's driver module, or None for the config's."""
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class BackUp:
    destination: Path | None
    """A file, a directory to name one in, or None for stdout."""
    config_path: str = DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Restore:
    backup_path: Path
    config_path: str = DEFAULT_CONFIG_NAME


ConfiguredArgs = (
    Run
    | Web
    | DurationsReport
    | Record
    | Snapshot
    | Watch
    | Renew
    | NextScreen
    | SetScreen
    | QueueScreen
    | UnqueueScreen
    | PanelTest
    | BackUp
    | Restore
)
"""The commands that read the config."""

Args = Init | ServiceUnit | WebUnit | ConfiguredArgs


def parse_args(argv: list[str] | None = None) -> Args:
    parser = _parser()
    namespace = parser.parse_args(argv)
    if namespace.command is None:
        return Run(
            _run_source(parser, namespace),
            config_path=namespace.config,
            verbose=namespace.verbose,
        )
    _reject_run_flags(parser, namespace)
    build: Callable[[argparse.Namespace], Args] = namespace.build
    return build(namespace)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="now-spinning")
    parser.add_argument("--version", action="version", version=__version__)
    _add_config_argument(parser, default=DEFAULT_CONFIG_NAME)
    _add_verbose_argument(parser, default=False)
    parser.add_argument(
        "--replay",
        metavar="PATH",
        help="Replay a recorded WAV instead of reading the device",
    )
    parser.add_argument(
        "--loop", action="store_true", help="Loop the replayed WAV (with --replay)"
    )
    subparsers = parser.add_subparsers(dest="command")

    def subcommand(
        name: str, build: Callable[[argparse.Namespace], Args], *, help: str
    ) -> argparse.ArgumentParser:
        subparser = subparsers.add_parser(name, help=help)
        subparser.set_defaults(build=build)
        # A subcommand's namespace is copied over the outer one, so any default
        # but SUPPRESS would overwrite a --config or -v given before the
        # subcommand.
        _add_config_argument(subparser, default=argparse.SUPPRESS)
        return subparser

    subcommand(
        "init",
        lambda given: Init(given.config),
        help="Write a starting config file and .env, then exit",
    )
    subcommand(
        "service-unit",
        lambda given: ServiceUnit(given.config),
        help="Print a systemd unit that runs this install, then exit",
    )
    subcommand(
        "web",
        lambda given: Web(given.config),
        help="Serve the web app to this machine's network",
    )
    subcommand(
        "web-unit",
        lambda given: WebUnit(given.config),
        help="Print a systemd unit that serves this install's web app, then exit",
    )
    durations_report = subcommand(
        _DURATIONS_REPORT,
        lambda given: DurationsReport(given.config, verbose=given.verbose),
        help="Print observed track durations that are missing from or "
        "contradict Discogs, then exit",
    )
    _add_verbose_argument(durations_report, default=argparse.SUPPRESS)
    record = subcommand(
        "record",
        lambda given: Record(given.seconds, given.config),
        help="Ask the running process to save the audio to a WAV beside its "
        "journal, wait until it is saved, then print its path",
    )
    record.add_argument("seconds", type=float, help="How long to record")
    snapshot = subcommand(
        "snapshot",
        lambda given: Snapshot(given.journal, given.config),
        help="Print the running process's open journal, with the entries it "
        "holds until what is playing is settled, then exit",
    )
    snapshot.add_argument(
        "journal",
        nargs="?",
        help="Print nothing and fail unless the open journal has this name",
    )
    subcommand(
        "next-screen",
        lambda given: NextScreen(given.config),
        help="Ask the running process to show the panel's next idle screen "
        "now, then print which it showed",
    )
    subcommand(
        "watch",
        lambda given: Watch(given.config),
        help="Print the running process's live state as it changes, a line of "
        "JSON each",
    )
    renew = subcommand(
        "renew",
        lambda given: Renew(Renewable(given.name), given.config),
        help="Ask the running process to fill a cache again from its source",
    )
    _add_name_argument(renew, Renewable, help="The cache")
    set_screen = subcommand(
        "set-screen",
        lambda given: SetScreen(IdleSlot(given.name), given.config),
        help="Ask the running process to show one idle screen now, then go on "
        "with the rotation from it",
    )
    _add_name_argument(set_screen, IdleSlot, help="The screen")
    queue_screen = subcommand(
        "queue-screen",
        lambda given: QueueScreen(IdleSlot(given.name), given.config),
        help="Ask the running process to show one idle screen at the rotation's "
        "next move, in place of any queued before it",
    )
    _add_name_argument(queue_screen, IdleSlot, help="The screen")
    subcommand(
        "unqueue-screen",
        lambda given: UnqueueScreen(given.config),
        help="Ask the running process to drop the queued idle screen",
    )
    test_panel = subcommand(
        "test-panel",
        lambda given: PanelTest(given.pattern, given.driver, given.config),
        help="Paint a test frame on the panel. Stop the service first",
    )
    test_panel.set_defaults(pattern=PanelPattern.FRAME)
    patterns = test_panel.add_mutually_exclusive_group()
    patterns.add_argument(
        "--clear",
        dest="pattern",
        action="store_const",
        const=PanelPattern.CLEAR,
        help="Clean a panel that shows a faint old image instead, by flashing it "
        "black and white many times",
    )
    patterns.add_argument(
        "--bar",
        dest="pattern",
        action="store_const",
        const=PanelPattern.BAR,
        help="Paint a card and grow its progress bar instead, to compare the black "
        "of the grown part with the rest",
    )
    patterns.add_argument(
        "--gray",
        dest="pattern",
        action="store_const",
        const=PanelPattern.GRAYS,
        help="Paint the panel's four shades in order instead",
    )
    test_panel.add_argument(
        "--driver", help="Try this Waveshare driver instead of the config's"
    )
    backup = subcommand(
        "backup",
        lambda given: BackUp(
            None if given.destination == "-" else Path(given.destination), given.config
        ),
        help="Write the history, the observed durations, and the config to one file",
    )
    backup.add_argument(
        "destination",
        nargs="?",
        default=".",
        help="A .tar.gz file, a directory to write a dated file in, or - for stdout "
        "(default: the current directory)",
    )
    restore = subcommand(
        "restore",
        lambda given: Restore(given.backup, given.config),
        help="Put back what a backup holds, refusing to overwrite any history or "
        "observed durations. Stop the service first",
    )
    restore.add_argument("backup", type=Path, help="The file that backup wrote")
    return parser


_DURATIONS_REPORT = "durations-report"


def _add_config_argument(parser: argparse.ArgumentParser, *, default: str) -> None:
    parser.add_argument(
        "-c",
        "--config",
        default=default,
        help=f"Path to the config file (default: {DEFAULT_CONFIG_NAME})",
    )


def _add_verbose_argument(
    parser: argparse.ArgumentParser, *, default: bool | str
) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=default,
        help="Enable debug logging",
    )


def _add_name_argument(
    parser: argparse.ArgumentParser, names: type[StrEnum], *, help: str
) -> None:
    parser.add_argument("name", choices=[name.value for name in names], help=help)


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
    if namespace.verbose and namespace.command != _DURATIONS_REPORT:
        parser.error(
            f"-v applies to a run or durations-report, not to {namespace.command}"
        )


@dataclass(frozen=True)
class LiveRun: ...


@dataclass(frozen=True)
class ReplayRun:
    path: str
    loop: bool = False


RunSource = LiveRun | ReplayRun


def _run_source(
    parser: argparse.ArgumentParser, namespace: argparse.Namespace
) -> RunSource:
    if namespace.replay is None:
        if namespace.loop:
            parser.error("--loop only applies to --replay")
        return LiveRun()
    return ReplayRun(namespace.replay, loop=namespace.loop)
