#!/usr/bin/env bash
# Set up EYEz on a Raspberry Pi (Raspberry Pi OS / Debian 12+) and (re)start it as a systemd
# service. Run on the Pi from the EYEz folder; safe to re-run (deploy.sh runs it on every deploy).
# Installs missing apt packages, creates eyez.env from the example on the first run, makes sure
# the data folder exists, then writes and restarts the service. SERVICE overrides the service
# name (default eyez).
set -euo pipefail
cd "$(dirname "$0")"
SERVICE=${SERVICE:-eyez}
DIR=$(pwd)

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
  { echo "EYEz needs Python 3.11 or newer (Raspberry Pi OS Bookworm or later)." >&2; exit 1; }

# Everything comes from apt (no pip/venv): Debian's OpenCV and PyAV are built for the Pi, and
# PyAV links the system FFmpeg, which has the Pi's hardware H.264 encoder (h264_v4l2m2m).
pkgs=(python3-opencv python3-av python3-numpy python3-fastapi python3-uvicorn v4l-utils)
missing=()
for p in "${pkgs[@]}"; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" || missing+=("$p")
done
if ((${#missing[@]})); then
  echo "Installing ${missing[*]}"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${missing[@]}"
fi

if [[ ! -f eyez.env ]]; then
  sed "s#@HOME@#$HOME#g" eyez.env.example > eyez.env
  echo "Created eyez.env from eyez.env.example."
fi
set -a; source ./eyez.env; set +a
DATA_DIR=${SURVEILLANCE_DATA_DIR:-$HOME/eyez-data}
mkdir -p "$DATA_DIR" || { echo "Cannot create $DATA_DIR (is the drive mounted?)" >&2; exit 1; }

# USB cameras belong to the video group.
id -nG "$USER" | grep -qw video || sudo usermod -aG video "$USER"

python3 -c 'import av, sys; sys.exit("h264_v4l2m2m" not in av.codecs_available)' ||
  echo "Note: h264_v4l2m2m not available; recordings will use software libx264 (slow on a Pi)."

sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null <<EOF
[Unit]
Description=EYEz surveillance NVR (USB webcams)
Wants=network-online.target
After=network-online.target time-sync.target
# Don't start (and write to the SD card) if the recordings drive isn't mounted.
RequiresMountsFor=$DATA_DIR

[Service]
User=$USER
SupplementaryGroups=video
WorkingDirectory=$DIR
EnvironmentFile=$DIR/eyez.env
ExecStart=/usr/bin/python3 -u $DIR/app.py
Restart=always
RestartSec=5
# Keep the Pi usable if something leaks; normal use is ~150 MB.
MemoryHigh=400M
MemoryMax=550M
TimeoutStopSec=20

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --quiet "$SERVICE"
sudo systemctl restart "$SERVICE"
sleep 4
if systemctl is-active --quiet "$SERVICE"; then
  echo "$SERVICE is running on ${SURVEILLANCE_HOST:-127.0.0.1}:${SURVEILLANCE_PORT:-8000}, data in $DATA_DIR."
  echo "Logs: journalctl -u $SERVICE -f"
else
  echo "$SERVICE did not start. Logs:" >&2
  journalctl -u "$SERVICE" -n 30 --no-pager >&2
  exit 1
fi
