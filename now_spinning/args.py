from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any

from .config import DEFAULT_CONFIG_NAME


@dataclass(frozen=True)
class Live:
    """Capture from the device, saving a copy where ``record`` names one."""

    record: str | None = None


@dataclass(frozen=True)
class Replay:
    """Replay a recorded WAV, over again where ``loop`` is set."""

    file: str
    loop: bool = False


Source = Live | Replay


@dataclass(frozen=True)
class Session:
    """A run of the analysis over one source."""

    source: Source
    config: str = DEFAULT_CONFIG_NAME
    verbose: bool = False


@dataclass(frozen=True)
class Command:
    """A subcommand: something done to an install rather than with one."""

    name: str
    config: str = DEFAULT_CONFIG_NAME
    verbose: bool = False


Args = Session | Command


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
    _add_config_argument(
        commands.add_parser(
            "durations-report",
            help="Print observed track durations that are missing from or "
            "contradict Discogs, then exit",
        ),
        default=argparse.SUPPRESS,
    )

    given = parser.parse_args(argv)
    if given.command is not None:
        _reject_session_flags(parser, given)
        return Command(given.command, config=given.config, verbose=given.verbose)
    return Session(_source(parser, given), config=given.config, verbose=given.verbose)


def _source(parser: argparse.ArgumentParser, given: argparse.Namespace) -> Source:
    """Which source the flags describe, refusing a flag of the other one.

    The parser cannot state that ``--loop`` requires ``--file`` and
    ``--record`` excludes it, so this is where those are checked, and the
    type constructed here is what makes them unrepresentable after it.
    """
    if given.file is None:
        if given.loop:
            parser.error("--loop only applies to --file replay, not live capture")
        return Live(record=given.record)
    if given.record:
        parser.error("--record only applies to live capture, not --file replay")
    return Replay(given.file, loop=given.loop)


def _reject_session_flags(
    parser: argparse.ArgumentParser, given: argparse.Namespace
) -> None:
    """Refuse a flag that describes a session, beside a subcommand that runs none.

    Accepting one and dropping it is the same failure the session flags are
    checked against each other to avoid. ``--verbose`` is not one of them: it
    sets the log level, which a subcommand uses as a session does.
    """
    flags = [
        flag
        for flag, value in (
            ("--file", given.file),
            ("--loop", given.loop),
            ("--record", given.record),
        )
        if value
    ]
    if flags:
        parser.error(f"{', '.join(flags)} applies to a session, not to {given.command}")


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
