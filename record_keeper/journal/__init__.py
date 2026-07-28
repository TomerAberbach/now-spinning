"""The session journal: the primary record of a run.

Every run appends JSONL records on the audio's own time base, and the terminal
log is a rendering of them — nothing is logged that isn't journaled. See
journal.md for the format and the record kinds.

Modules write records with ``journal.write(records.SomeThing(...))``.
"""

from .writer import Journal, close, configure, current, elapsed, prune, write

__all__ = [
    "Journal",
    "close",
    "configure",
    "current",
    "elapsed",
    "prune",
    "write",
]
