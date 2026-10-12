from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
EXAMPLES = REPO_ROOT / "examples"
EXAMPLE_DIRS = sorted(path.parent for path in EXAMPLES.glob("*/data.jsonl"))
