from __future__ import annotations

import argparse
from dataclasses import dataclass


@dataclass
class Args:
    config: str = "config.toml"
    file: str | None = None
    loop: bool = False
    record: str | None = None
    durations_report: bool = False
    verbose: bool = False


def parse_args(argv: list[str] | None = None) -> Args:
    parser = argparse.ArgumentParser(prog="record_keeper")
    parser.add_argument("-c", "--config", help="Path to config.toml")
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

    args = parser.parse_args(argv, namespace=Args())
    if args.record and args.file:
        parser.error("--record only applies to live capture, not --file replay")
    if args.loop and not args.file:
        parser.error("--loop only applies to --file replay, not live capture")

    return args
