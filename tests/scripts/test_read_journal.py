import json
import subprocess
import sys
from pathlib import Path

from tests.paths import REPO_ROOT


def test_an_entry_missing_a_field_of_todays_still_prints(tmp_path: Path) -> None:
    journal_path = tmp_path / "journal.jsonl"
    seeded = {"seq": 1, "t": 12.5, "kind": "playhead.seeded", "position": "A1"}
    journal_path.write_text(json.dumps(seeded))

    read = subprocess.run(
        [
            sys.executable,
            REPO_ROOT / "scripts" / "debug" / "read_journal.py",
            journal_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert '12.5  playhead.seeded {"position": "A1"}' in read.stdout
