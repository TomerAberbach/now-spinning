#!/usr/bin/env bash
# One-time Pi setup: system deps, uv, project env, config stubs.
# Run on the Pi from the repo root: scripts/pi-setup.sh
set -euo pipefail

cd "$(dirname "$0")/.."

echo "==> Installing PortAudio runtime"
sudo apt-get update
sudo apt-get install -y libportaudio2

if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then
  echo "==> Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

echo "==> Installing project dependencies"
uv sync

if [ ! -f config.toml ]; then
  cp config.example.toml config.toml
  echo "==> Created config.toml from example — edit it (audio device, webhook URL)"
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "==> Created .env from example — fill in ACR_* and DISCOGS_TOKEN"
fi

if ! id -nG "$USER" | grep -qw audio; then
  echo "==> Adding $USER to the audio group (log out and back in for it to apply)"
  sudo usermod -aG audio "$USER"
fi

# Raspberry Pi OS keeps the systemd journal in RAM by default; the service's
# logs would vanish on reboot. Persisting them to disk makes past sessions
# debuggable (journalctl caps disk usage on its own).
if [ ! -d /var/log/journal ]; then
  echo "==> Enabling persistent journald logs"
  sudo mkdir -p /var/log/journal
  sudo systemd-tmpfiles --create --prefix /var/log/journal
  sudo systemctl restart systemd-journald
fi

echo
echo "Setup complete. Next steps:"
echo "  0. Exit and re-enter SSH so uv (and the audio group) take effect"
echo "  1. Edit .env and config.toml"
echo "  2. Find your audio device name: uv run python -m sounddevice"
echo "  3. Test in the foreground:      uv run record-keeper --config config.toml -v"
echo "  4. Install the service:         scripts/pi-install-service.sh"
