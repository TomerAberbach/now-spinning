#!/usr/bin/env bash
# Install and start the systemd service, substituting the current user and
# repo path into the unit. Run on the Pi from the repo root.
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"

sed -e "s|^User=.*|User=$USER|" \
    -e "s|^WorkingDirectory=.*|WorkingDirectory=$repo_root|" \
    -e "s|^ExecStart=.*|ExecStart=$HOME/.local/bin/uv run record-keeper --config config.toml|" \
    "$repo_root/systemd/record-keeper.service" |
  sudo tee /etc/systemd/system/record-keeper.service >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable --now record-keeper

echo "Service installed and started. Follow logs with:"
echo "  journalctl -u record-keeper -f"
