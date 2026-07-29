#!/usr/bin/env bash
# One-time Pi setup: system deps, uv, project env, config stubs.
# Run on the Pi from the repo root: scripts/pi-setup.sh [--no-eink]
#
#   --no-eink   Skip the e-ink display: no Pillow, SPI, or Waveshare driver,
#               and the display stays off in a freshly created config.toml.
set -euo pipefail

cd "$(dirname "$0")/.."

eink=1
for arg in "$@"; do
  case "$arg" in
    --no-eink) eink=0 ;;
    *) echo "Unknown option: $arg (use --no-eink)" >&2; exit 2 ;;
  esac
done

echo "==> Installing PortAudio and text shaping runtimes"
sudo apt-get update
# Pillow loads fribidi at runtime to shape text, and sets type unkerned when it
# is missing, so the panel would quietly disagree with the rendering goldens.
sudo apt-get install -y libportaudio2 libfribidi0

if ! command -v uv >/dev/null && [ ! -x "$HOME/.local/bin/uv" ]; then
  echo "==> Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

echo "==> Installing project dependencies"
if [ "$eink" -eq 1 ]; then
  uv sync --extra eink
else
  uv sync
fi

if [ ! -f config.toml ]; then
  cp config.example.toml config.toml
  if [ "$eink" -eq 0 ]; then
    # The example enables the display; turn it off when it's being skipped.
    # Scoped to the section: every optional feature has an enabled=, and an
    # unscoped substitution would switch off the journal and webhook too.
    sed -i '/^\[eink\]/,/^\[/ s/^enabled = true/enabled = false/' config.toml
  fi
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

if [ "$eink" -eq 1 ]; then
  # The e-ink display: enable SPI, the GPIO/SPI Python deps, and Waveshare's
  # driver library (not on PyPI). A later `uv sync` prunes these, so re-running
  # this script re-installs them. Skip the whole block with --no-eink.
  echo "==> Setting up the e-ink display (pass --no-eink to skip)"
  # lgpio has no prebuilt wheel for the Pi and compiles from source: it needs
  # SWIG and a C toolchain (absent on Raspberry Pi OS Lite) to build, and the
  # liblgpio C library to link against. Install them first.
  sudo apt-get install -y git swig python3-dev build-essential liblgpio-dev
  sudo raspi-config nonint do_spi 0
  uv pip install spidev gpiozero lgpio
  if [ ! -d "$HOME/e-Paper" ]; then
    git clone --depth 1 https://github.com/waveshareteam/e-Paper "$HOME/e-Paper"
  fi
  uv pip install "$HOME/e-Paper/RaspberryPi_JetsonNano/python"
fi

echo
echo "Setup complete. Next steps:"
echo "  0. Exit and re-enter SSH so uv (and the audio group) take effect"
echo "  1. Edit .env and config.toml"
if [ "$eink" -eq 1 ]; then
  echo "     (set [eink] driver to your panel's module; SPI needs a reboot)"
fi
echo "  2. Find your audio device name: uv run python -m sounddevice"
echo "  3. Test in the foreground:      uv run record-keeper --config config.toml -v"
echo "  4. Install the service:         scripts/pi-install-service.sh"
