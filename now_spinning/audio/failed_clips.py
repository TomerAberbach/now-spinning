from __future__ import annotations

import asyncio
import wave
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .. import journal
from ..clock import utc_now
from ..config import ClipsConfig
from ..journal import entries
from ..thread import to_thread
from .clips import UnmixedClip, pcm_to_wav_bytes
from .wav import read_frames


class FailedClips:
    """The clips no accepted identification came of, as WAVs of the source's own
    rate and channels: a mixed-down clip no longer holds either channel."""

    def __init__(
        self, config: ClipsConfig, *, wall_clock: Callable[[], datetime] = utc_now
    ):
        self._dir = config.dir
        self._max_clips = config.max_clips
        self._wall_clock = wall_clock
        self._saves: set[asyncio.Task[None]] = set()

    def keep(self, unmixed_clip: UnmixedClip, attempt: int) -> None:
        save = asyncio.create_task(
            self._save(unmixed_clip, attempt), name="identify.save_clip"
        )
        self._saves.add(save)
        save.add_done_callback(self._saves.discard)

    async def aclose(self, *, deadline_s: float = 5.0) -> None:
        """Leaves a save still running at the deadline behind on its thread."""
        if not self._saves:
            return
        _, hung = await asyncio.wait(self._saves, timeout=deadline_s)
        for save in hung:
            save.cancel()
            journal.write(
                entries.OffloadTimedOut(task="identify.save_clip", waited_s=deadline_s)
            )

    async def _save(self, unmixed_clip: UnmixedClip, attempt: int) -> None:
        try:
            path = await to_thread(self._write, unmixed_clip, attempt)
        except Exception as error:  # noqa: BLE001 - a lost clip must not stop the process
            journal.write(entries.OffloadFailed.of(error, task="identify.save_clip"))
            return
        journal.write(entries.IdentifyClipSaved(attempt=attempt, path=path.name))

    def _write(self, unmixed_clip: UnmixedClip, attempt: int) -> Path:
        stamp = self._wall_clock().strftime("%Y%m%d-%H%M%S-%f")
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self._dir / f"{stamp}-attempt-{attempt}.wav"
        path.write_bytes(pcm_to_wav_bytes(unmixed_clip.pcm, unmixed_clip.sample_rate))
        # A Pi boots on the clock it last saved, so the clip just written can be
        # stamped the oldest.
        others = sorted(set(self._dir.glob("*-attempt-*.wav")) - {path})
        for stale_path in others[: max(0, len(others) - self._max_clips + 1)]:
            stale_path.unlink(missing_ok=True)
        return path


def read_failed_clip(path: Path) -> UnmixedClip:
    with wave.open(str(path), "rb") as wav:
        return UnmixedClip(pcm=read_frames(wav), sample_rate=wav.getframerate())
