#!/usr/bin/env bash
# Copy EYEz from this computer to the Raspberry Pi and (re)start it there. Needs ssh key access
# to the Pi (on Windows, run it from Git Bash). Settings come from scripts/linux/deploy.env
# (copy deploy.env.example). Camera/recording settings live in eyez.env on the Pi.
#   scripts/linux/deploy.sh            EYEz, plus the Telegram alerts if notify.env exists
#   scripts/linux/deploy.sh --notify   only the Telegram alerts; EYEz keeps recording
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)

[[ -f "$HERE/deploy.env" ]] && source "$HERE/deploy.env"
: "${PI_HOST:?set PI_HOST in scripts/linux/deploy.env (copy deploy.env.example)}"
REMOTE_DIR=${REMOTE_DIR:-eyez}
SERVICE=${SERVICE:-eyez}

SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8)
if [[ -n "${PI_IP:-}" ]]; then  # mDNS (*.local) can be flaky, especially from Windows
  SSH+=(-o "HostName=$PI_IP")
fi

deploy_notify() {
  [[ -f "$HERE/notify.env" ]] ||
    { echo "No scripts/linux/notify.env: copy notify.env.example and fill it in." >&2; exit 1; }
  tar -C "$ROOT" -cf - notify.py -C "$HERE" install_notify.sh notify.env |
    "${SSH[@]}" "$PI_HOST" "umask 077 && mkdir -p ~/$REMOTE_DIR && tar --no-same-permissions -xf - -C ~/$REMOTE_DIR"
  "${SSH[@]}" "$PI_HOST" "SERVICE=$SERVICE bash ~/$REMOTE_DIR/install_notify.sh"
}
if [[ "${1:-}" == "--notify" ]]; then
  deploy_notify
  exit
fi

# Ship only what the server needs (no Windows tray launcher, .ps1 scripts or docs).
tar -C "$ROOT" -cf - app.py camera.py config.py motion.py night_vision.py recorder.py storage.py static \
  -C "$HERE" install.sh eyez.env.example |
  "${SSH[@]}" "$PI_HOST" "mkdir -p ~/$REMOTE_DIR && tar -xf - -C ~/$REMOTE_DIR"

"${SSH[@]}" "$PI_HOST" "SERVICE=$SERVICE bash ~/$REMOTE_DIR/install.sh"
[[ ! -f "$HERE/notify.env" ]] || deploy_notify
