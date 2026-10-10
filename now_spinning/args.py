from __future__ import annotations

import argparse
from dataclasses import dataclass

from .config import DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Run:
    source: RunSource
    config_path: str = DEFAULT_CONFIG_NAME
    verbose: bool = False


@dataclass(frozen=True)
class Command:
    name: str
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


Args = Run | Command | Record | Snapshot


def parse_args(argv: list[str] | None = None) -> Args:
    parser = argparse.ArgumentParser(prog="now-spinning")
    _add_shared_arguments(parser, subcommand=False)
    parser.add_argument(
        "--replay",
        metavar="PATH",
        help="Replay a recorded WAV instead of capturing from the device",
    )
    parser.add_argument(
        "--loop", action="store_true", help="Loop the replayed WAV (with --replay)"
    )

    subparsers = parser.add_subparsers(dest="command")
    # A subcommand's namespace is copied over the outer one, so any default
    # but SUPPRESS would overwrite a --config or -v given before the
    # subcommand.
    _add_shared_arguments(
        subparsers.add_parser(
            "init", help="Write a starting config file and .env, then exit"
        ),
        subcommand=True,
    )
    _add_shared_arguments(
        subparsers.add_parser(
            "service-unit",
            help="Print a systemd unit that runs this install, then exit",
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
    _add_shared_arguments(record, subcommand=True)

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
    _add_shared_arguments(snapshot, subcommand=True)

    namespace = parser.parse_args(argv)
    if namespace.command == "record":
        _reject_run_flags(parser, namespace)
        return Record(namespace.seconds, config_path=namespace.config)
    if namespace.command == "snapshot":
        _reject_run_flags(parser, namespace)
        return Snapshot(namespace.journal, config_path=namespace.config)
    if namespace.command is not None:
        _reject_run_flags(parser, namespace)
        return Command(
            namespace.command, config_path=namespace.config, verbose=namespace.verbose
        )
    return Run(
        _run_source(parser, namespace),
        config_path=namespace.config,
        verbose=namespace.verbose,
    )


@dataclass(frozen=True)
class LiveRun: ...


@dataclass(frozen=True)
class ReplayRun:
    path: str
    loop: bool = False


RunSource = LiveRun | ReplayRun


def _add_shared_arguments(parser: argparse.ArgumentParser, *, subcommand: bool) -> None:
    """The arguments a run and every subcommand take, in either position."""
    parser.add_argument(
        "-c",
        "--config",
        default=argparse.SUPPRESS if subcommand else DEFAULT_CONFIG_NAME,
        help=f"Path to the config file (default: {DEFAULT_CONFIG_NAME})",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS if subcommand else False,
        help="Enable debug logging",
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
            parser.error("--loop only applies to --replay, not live capture")
        return LiveRun()
    return ReplayRun(namespace.replay, loop=namespace.loop)
