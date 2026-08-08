"""The listening history: what was played, kept for good.

One file per month of JSONL lines, appended as records play and never
pruned (see docs/history.md). :mod:`.sink` writes them and :mod:`.reader`
reads them back, and the format is the two modules' shared business rather
than something a caller has to know.
"""

from .reader import History, Played, read
from .sink import HistorySink

__all__ = ["History", "HistorySink", "Played", "read"]
