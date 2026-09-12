"""The listening history: what was played, kept for good.

One file per month of JSONL lines, appended as records play and never
pruned (see docs/history.md). The archive the analytics read, as against
the journals, which record how one session was decided.

The format is this package's business. :mod:`.files` holds the mechanics
every kind of line shares, :mod:`.reader` reads the archive back as the
questions asked of it, and :mod:`.facts` and :mod:`.suggestions` hold the
lines a fact and a suggestion leave. The sink that writes listens is
:mod:`now_spinning.notify.history`, because it consumes playback events.
A caller receives a :class:`History` and never a line.
"""

from .facts import Told
from .reader import History, Played, read

__all__ = ["History", "Played", "Told", "read"]
