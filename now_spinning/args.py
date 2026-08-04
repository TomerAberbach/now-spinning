from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any

from .config import DEFAULT_CONFIG_NAME


@dataclass
class Args:
    command: str | None = None  # a subcommand, or None to run a session
    config: str = DEFAULT_CONFIG_NAME
    file: str | None = None
    loop: bool = False
    record: str | None = None
    durations_report: bool = False
    verbose: bool = False


def parse_args(argv: list[str] | None = None) -> Args:
    parser = argparse.ArgumentParser(prog="now-spinning")
    _add_config_argument(parser, default=DEFAULT_CONFIG_NAME)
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

    commands = parser.add_subparsers(dest="command")
    _add_config_argument(
        commands.add_parser(
            "init", help="Write a starting config file and .env, then exit"
        ),
        default=argparse.SUPPRESS,
    )
    _add_config_argument(
        commands.add_parser(
            "service-unit",
            help="Print a systemd unit that runs this install, then exit",
        ),
        default=argparse.SUPPRESS,
    )

    args = parser.parse_args(argv, namespace=Args())
    if args.command is not None:
        _reject_session_flags(parser, args)
        return args
    if args.record and args.file:
        parser.error("--record only applies to live capture, not --file replay")
    if args.loop and not args.file:
        parser.error("--loop only applies to --file replay, not live capture")

    return args


def _reject_session_flags(parser: argparse.ArgumentParser, args: Args) -> None:
    """Refuse a flag that describes a session, beside a subcommand that runs none.

    Accepting one and dropping it is the same failure the session flags are
    checked against each other to avoid. ``--verbose`` is not one of them: it
    sets the log level, which a subcommand uses as a session does.
    """
    given = [
        flag
        for flag, value in (
            ("--file", args.file),
            ("--loop", args.loop),
            ("--record", args.record),
            ("--durations-report", args.durations_report),
        )
        if value
    ]
    if given:
        parser.error(f"{', '.join(given)} applies to a session, not to {args.command}")


def _add_config_argument(parser: argparse.ArgumentParser, default: str | Any) -> None:
    """Give ``parser`` the ``--config`` every command takes.

    A subcommand parses into a namespace of its own that is copied over the
    outer one afterwards, so a subcommand's default is ``SUPPRESS``. Any other
    default would overwrite a ``--config`` given before the subcommand.
    """
    parser.add_argument(
        "-c",
        "--config",
        default=default,
        help=f"Path to the config file (default: {DEFAULT_CONFIG_NAME})",
    )
