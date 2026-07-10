#!/usr/bin/env bash
# Sync this repo to the Pi (run from your computer). Re-run after any change.
# Usage: scripts/sync-to-pi.sh [user@host]
set -euo pipefail

host="${1:-pi@record-keeper.local}"
repo_root="$(cd "$(dirname "$0")/.." && pwd)"

rsync -av --delete \
  --filter=':- .gitignore' \
  --exclude '.git' \
  --exclude '.jj' \
  "$repo_root/" "$host:~/record-keeper/"

echo "Synced to $host:~/record-keeper/"
echo "If the service is already installed, restart it: ssh $host sudo systemctl restart record-keeper"
