from __future__ import annotations


class SessionGeneration:
    def __init__(self) -> None:
        self._value = 0

    @property
    def value(self) -> int:
        return self._value

    def bump(self) -> None:
        self._value += 1

    def still_current(self, stamped: int) -> bool:
        return stamped == self._value
