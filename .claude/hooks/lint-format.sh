#!/bin/bash
# Exit code 2 sends the output to Claude
FILE=$(jq -r '.tool_input.file_path')
case "$FILE" in
  "$CLAUDE_PROJECT_DIR"/*) ;;
  *) exit 0 ;;
esac
cd "$CLAUDE_PROJECT_DIR" || exit 1
STATUS=0
case "$FILE" in
  *.py)
    uv run ruff check --fix "$FILE" >&2 || STATUS=2
    uv run ruff format "$FILE" >&2 || STATUS=2
    ;;
  # mdformat reads a skill's `---` frontmatter delimiters as thematic breaks
  "$CLAUDE_PROJECT_DIR"/.claude/*) ;;
  *.md)
    uv run mdformat "$FILE" >&2 || STATUS=2
    ;;
esac
exit $STATUS
