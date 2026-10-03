"""Rewrite an install's journals, history and config from the old names to the
current vocabulary. Run once on an install written before the renames, with the
service stopped:

    uv run python scripts/migrate_names.py /path/to/install

It reads the config for the journal and history directories, rewrites every
JSONL line in place through a temp file, and renames the config keys it knows.
Idempotent: a line already in the new vocabulary is written back unchanged.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any


def main(argv: list[str]) -> int:
    install = Path(argv[1] if len(argv) > 1 else ".").resolve()
    config_path = install / "config.toml"
    config: dict[str, Any] = tomllib.loads(config_path.read_text())
    print(f"config: {rewrite_config(config_path)} key(s) renamed")
    journals = install / _directory(config, "journal", "journals")
    history = install / _directory(config, "history", "history")
    for directory, migrate in (
        (journals, migrate_journal_line),
        (history, migrate_history_line),
    ):
        if not directory.is_dir():
            print(f"{directory}: absent")
            continue
        for path in sorted(directory.glob("*.jsonl")):
            print(f"{path.name}: {rewrite_jsonl(path, migrate)} line(s) rewritten")
    return 0


def rewrite_config(path: Path) -> int:
    text = path.read_text()
    changed = 0
    for old, new in CONFIG_KEYS.items():
        text, n = re.subn(rf"^(\s*){old}\b", rf"\1{new}", text, flags=re.MULTILINE)
        changed += n
    if changed:
        path.write_text(text)
    return changed


CONFIG_KEYS = {
    "max_music_gap_s": "max_music_dropout_s",
    "clip_s": "min_clip_s",
    "ring_s": "max_clip_s",
}


def _directory(config: dict[str, Any], section: str, default: str) -> str:
    settings: dict[str, Any] = config.get(section, {})
    return str(settings.get("dir", default))


def migrate_journal_line(entry: dict[str, Any]) -> dict[str, Any]:
    entry["kind"] = KINDS.get(entry.get("kind", ""), entry.get("kind"))
    for old, new in FIELDS.items():
        if old in entry and new not in entry:
            entry[new] = entry.pop(old)
    for key in ("from_state", "to_state", "state"):
        if entry.get(key) in STATES:
            entry[key] = STATES[entry[key]]
    if entry.get("group") in GROUPS:
        entry["group"] = GROUPS[entry["group"]]
    if entry.get("work") in WORK:
        entry["work"] = WORK[entry["work"]]
    return entry


KINDS = {
    "session.started": "process.started",
    "session.running": "process.running",
    "session.stopped": "process.stopped",
    "session.signal": "process.signal",
    "state.transition": "turntable.transitioned",
    "recording.started": "wav.started",
    "recording.first_block": "wav.first_block",
    "recording.stopped": "wav.stopped",
    "recording.failed": "wav.failed",
    "runout.held": "run_out.held",
    "runout.suppressed": "run_out.dropped",
    "runout.confirmed": "run_out.confirmed",
    "gap.suppressed": "gap.dropped",
    "identify.no_match": "identify.unrecognized",
    "history.recorded": "history.listen_recorded",
    "history.corrected": "history.listen_corrected",
    "duration.cache_unwritable": "cache.unwritable",
    "duration.cache_writable": "cache.writable",
    "work.cache_unwritable": "cache.unwritable",
    "work.cache_writable": "cache.writable",
    "collection.cache_unwritable": "cache.unwritable",
}
FIELDS = {
    "prev": "from_state",
    "next": "to_state",
    "playhead_ms": "offset_ms",
    "play_next_release_id": "suggestion_release_id",
}
STATES = {"run_out_groove": "run_out"}
WORK = {"rematch": "held_identification"}


def migrate_history_line(line: dict[str, Any]) -> dict[str, Any]:
    fact = line.get("fact")
    if isinstance(fact, dict):
        fact_fields: dict[str, Any] = fact  # pyright: ignore[reportUnknownVariableType]
        group = fact_fields.get("group")
        if group in GROUPS:
            fact_fields["group"] = GROUPS[group]
    return line


GROUPS = {"shelf": "collection", "archive": "history"}


def rewrite_jsonl(path: Path, migrate: Any) -> int:
    changed = 0
    temp = path.with_name(path.name + ".migrating")
    with path.open() as source, temp.open("w") as target:
        for raw in source:
            stripped = raw.rstrip("\n")
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue  # a torn last line
            rewritten = json.dumps(
                migrate(parsed), ensure_ascii=False, separators=(",", ":")
            )
            if rewritten != stripped:
                changed += 1
            target.write(rewritten + "\n")
        target.flush()
        os.fsync(target.fileno())
    os.replace(temp, path)
    return changed


if __name__ == "__main__":
    sys.exit(main(sys.argv))
