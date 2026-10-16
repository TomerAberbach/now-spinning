"""The parts of ``sounddevice`` this program uses.

PortAudio's wrapper ships no types of its own, and what the device source
touches is four calls wide. Typing them here keeps that boundary checked
instead of ``Any``.
"""

from collections.abc import Callable
from typing import Any

import numpy as np
from numpy.typing import NDArray

def query_devices(device: int | str | None = ..., kind: str | None = ...) -> Any: ...

class InputStream:
    def __init__(
        self,
        *,
        device: int | str | None = ...,
        samplerate: float | None = ...,
        channels: int | None = ...,
        dtype: str | None = ...,
        blocksize: int | None = ...,
        callback: Callable[[NDArray[np.int16], int, Any, Any], None] | None = ...,
    ) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...
