"""Send saved clips to the identifier again, each in several variations.

Usage:
    uv run python scripts/debug/resend_clips.py <clip.wav>... [--config config.toml]

Prints what each variation is identified as, so a change to how a clip is made
can be judged on clips that failed. Every variation is a real identify call.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from install_args import install_config

from now_spinning.analyze.identify_scheduler import STRETCHED
from now_spinning.audio.clips import UnmixedClip, build_clip
from now_spinning.audio.failed_clips import read_failed_clip
from now_spinning.audio.pcm import frames_for
from now_spinning.identify import build_identifier
from now_spinning.identify.identification import Identifier, IdentifyOutcome, Recognized


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+")
    parser.add_argument("--config")
    args = parser.parse_args()
    config = install_config(args.config)
    try:
        identifier = build_identifier(config.identify, config.secrets)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    asyncio.run(_resend(identifier, args.clips))
    return 0


async def _resend(identifier: Identifier, paths: list[Path]) -> None:
    try:
        for path in paths:
            print(path.name)
            for name, (variation, stretch) in _variations(
                read_failed_clip(path)
            ).items():
                outcome = await identifier.identify(
                    build_clip(variation, stretch=stretch).wav
                )
                print(f"  {name:<18} {_described(outcome)}")
    finally:
        await identifier.aclose()


def _described(outcome: IdentifyOutcome) -> str:
    if not isinstance(outcome, Recognized):
        return type(outcome).__name__
    best = outcome.best
    return f"{best.confidence:>3g}  {best.artist!r}  {best.title!r}"


def _variations(clip: UnmixedClip) -> dict[str, tuple[UnmixedClip, float]]:
    channels = {
        f"channel {channel + 1} alone": UnmixedClip(
            clip.pcm[:, channel : channel + 1], clip.sample_rate
        )
        for channel in range(clip.pcm.shape[1])
        if clip.pcm.shape[1] > 1
    }
    later = {
        f"from {seconds:g} s in": UnmixedClip(
            clip.pcm[frames_for(seconds, clip.sample_rate) :], clip.sample_rate
        )
        for seconds in _STARTS_S
    }
    stretched = {f"stretched {stretch:g}": (clip, stretch) for stretch in STRETCHED}
    return {
        "as played": (clip, 1.0),
        **stretched,
        **{name: (variation, 1.0) for name, variation in channels.items()},
        **{name: (variation, 1.0) for name, variation in later.items()},
    }


# The shortest moves a clip off where it began, and the longest past its first
# seconds.
_STARTS_S = (0.25, 1.0, 3.0)


if __name__ == "__main__":
    sys.exit(main())
