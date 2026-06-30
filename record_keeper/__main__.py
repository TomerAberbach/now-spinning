"""Entry point: load config, wire components, run, handle signals."""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from .catalog.discogs import load_or_fetch_collection
from .config import load_config
from .identify.acrcloud import AcrClient
from .notify.webhook import WebhookNotifier
from .orchestrator import Orchestrator


def _build_source(args, config):
    if args.file:
        from .audio.source_file import FileSource

        return FileSource(args.file, loop=args.loop)
    from .audio.capture import DeviceCapture

    return DeviceCapture(config.audio)


def main(argv: list[str] | None = None) -> int:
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
        "-v", "--verbose", action="store_true", help="Enable debug logging"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    config = load_config(args.config)

    collection = load_or_fetch_collection(config.discogs, config.secrets.discogs_token)
    logging.getLogger("record_keeper").info(
        "Loaded %d releases from Discogs collection", len(collection.releases)
    )

    acr = AcrClient(
        config.acr,
        config.secrets.acr_access_key,
        config.secrets.acr_access_secret,
    )
    notifier = WebhookNotifier(config.webhook)
    source = _build_source(args, config)

    orchestrator = Orchestrator(config, source, collection, acr, notifier)

    def _handle_signal(signum, _frame):
        logging.getLogger("record_keeper").info("Signal %s — shutting down", signum)
        orchestrator.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    orchestrator.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
