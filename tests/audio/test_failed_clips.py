from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from now_spinning.audio.clips import UnmixedClip
from now_spinning.audio.failed_clips import FailedClips, read_failed_clip
from now_spinning.config import ClipsConfig


async def test_a_kept_clip_reads_back_with_both_channels(tmp_path: Path) -> None:
    stereo = np.array([[1, -2], [3, -4], [5, -6]], dtype=np.int16)
    failed_clips = FailedClips(ClipsConfig(dir=tmp_path))

    failed_clips.keep(UnmixedClip(stereo, 44_100), attempt=1)
    await failed_clips.aclose()

    (path,) = tmp_path.iterdir()
    read = read_failed_clip(path)
    assert read.sample_rate == 44_100
    assert np.array_equal(read.pcm, stereo)


async def test_the_oldest_clips_past_the_maximum_are_deleted(tmp_path: Path) -> None:
    await keep_at(tmp_path, day=1)
    await keep_at(tmp_path, day=2)

    await keep_at(tmp_path, day=3)

    assert kept_days(tmp_path) == ["02", "03"]


async def test_a_clip_kept_on_a_clock_behind_is_not_the_one_deleted(
    tmp_path: Path,
) -> None:
    await keep_at(tmp_path, day=2)
    await keep_at(tmp_path, day=3)

    await keep_at(tmp_path, day=1)

    assert kept_days(tmp_path) == ["01", "03"]


async def keep_at(directory: Path, *, day: int) -> None:
    failed_clips = FailedClips(
        ClipsConfig(dir=directory, max_clips=2),
        wall_clock=lambda: datetime(2026, 12, day, tzinfo=UTC),
    )
    failed_clips.keep(UnmixedClip(np.zeros((10, 2), dtype=np.int16), 44_100), 1)
    await failed_clips.aclose()


def kept_days(directory: Path) -> list[str]:
    return sorted(path.name[6:8] for path in directory.iterdir())
