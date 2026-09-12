from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any

from .config import DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class LiveRun:
    wav_path: str | None = None


@dataclass(frozen=True)
class ReplayRun:
    path: str
    loop: bool = False


RunSource = LiveRun | ReplayRun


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


Args = Run | Command


def parse_args(argv: list[str] | None = None) -> Args:
    parser = argparse.ArgumentParser(prog="now-spinning")
    _add_config_argument(parser, default=DEFAULT_CONFIG_NAME)
    parser.add_argument(
        "--replay",
        metavar="PATH",
        help="Replay a recorded WAV instead of capturing from the device",
    )
    parser.add_argument(
        "--loop", action="store_true", help="Loop the replayed WAV (with --replay)"
    )
    parser.add_argument(
        "--wav",
        metavar="PATH",
        help="Also save the live capture to a WAV file, for a later --replay",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )

    subparsers = parser.add_subparsers(dest="command")
    # A subcommand's namespace is copied over the outer one, so any default
    # but SUPPRESS would overwrite a --config given before the subcommand.
    _add_config_argument(
        subparsers.add_parser(
            "init", help="Write a starting config file and .env, then exit"
        ),
        default=argparse.SUPPRESS,
    )
    _add_config_argument(
        subparsers.add_parser(
            "service-unit",
            help="Print a systemd unit that runs this install, then exit",
        ),
        default=argparse.SUPPRESS,
    )
    _add_config_argument(
        subparsers.add_parser(
            "durations-report",
            help="Print observed track durations that are missing from or "
            "contradict Discogs, then exit",
        ),
        default=argparse.SUPPRESS,
    )

    namespace = parser.parse_args(argv)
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


def _run_source(
    parser: argparse.ArgumentParser, namespace: argparse.Namespace
) -> RunSource:
    if namespace.replay is None:
        if namespace.loop:
            parser.error("--loop only applies to --replay, not live capture")
        return LiveRun(wav_path=namespace.wav)
    if namespace.wav:
        parser.error("--wav only applies to live capture, not --replay")
    return ReplayRun(namespace.replay, loop=namespace.loop)


def _reject_run_flags(
    parser: argparse.ArgumentParser, namespace: argparse.Namespace
) -> None:
    flags = [
        flag
        for flag, value in (
            ("--replay", namespace.replay),
            ("--loop", namespace.loop),
            ("--wav", namespace.wav),
        )
        if value
    ]
    if flags:
        parser.error(f"{', '.join(flags)} applies to a run, not to {namespace.command}")


def _add_config_argument(parser: argparse.ArgumentParser, default: str | Any) -> None:
    parser.add_argument(
        "-c",
        "--config",
        default=default,
        help=f"Path to the config file (default: {DEFAULT_CONFIG_NAME})",
    )
