"""The session's generation: what it believes is on the turntable, as a number.

Work that runs off the loop is started under one belief and comes back under
whatever the session believes by then, which may be a different record, or the
same record a needle drop ago. Neither is something a result can be applied to:
a play offset measured against one track seeds the wrong place in another.

So the belief carries a number, whoever offloads work stamps the value it
started under, and the answer is checked against the current one before it is
allowed to land. The session's own layers bump it — a seed replaces what is
playing, a playhead reset ends it — and the peers that do the offloading only
ever read and compare.

A generation is always named by its owner: this one is the session's, and the
collection keeps its own for its membership. Offloaded work must stamp or wait
on the right one. Shared rather than owned by either side, for the same reason
:mod:`record_keeper.playback` is: identification is one offloaded thing today
and the fuzzy match behind an unrecognized record wants to be a second, and a
counter each would drift.
"""

from __future__ import annotations


class SessionGeneration:
    """A count of how many times the session has changed its mind."""

    def __init__(self) -> None:
        self._value = 0

    @property
    def value(self) -> int:
        """What to stamp work being sent off with."""
        return self._value

    def bump(self) -> None:
        """The session concluded something new; anything outstanding is stale."""
        self._value += 1

    def still_current(self, stamped: int) -> bool:
        """Whether work stamped with ``stamped`` is about what is playing now."""
        return stamped == self._value
