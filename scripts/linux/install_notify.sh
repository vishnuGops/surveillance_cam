#!/usr/bin/env bash
# Set up EYEz's Telegram alerts as a systemd service and (re)start it. Run on the Pi from the EYEz
# folder (deploy.sh --notify does that); safe to re-run. Does not touch or restart EYEz itself.
set -euo pipefail
cd "$(dirname "$0")"
SERVICE=${SERVICE:-eyez}-notify
DIR=$(pwd)

chmod 600 notify.env
grep -qE '^TELEGRAM_BOT_TOKEN=.+' notify.env ||
  { echo "Set TELEGRAM_BOT_TOKEN in notify.env first." >&2; exit 1; }

# StateDirectory is /var/lib/$SERVICE: the paired chat, snooze, and problems already reported.
sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null <<EOF
[Unit]
Description=EYEz Telegram alerts
Wants=network-online.target
After=network-online.target time-sync.target

[Service]
User=$USER
SupplementaryGroups=video
WorkingDirectory=$DIR
EnvironmentFile=$DIR/notify.env
StateDirectory=$SERVICE
StateDirectoryMode=0700
ExecStart=/usr/bin/python3 -u $DIR/notify.py
Restart=always
RestartSec=10
Nice=5
MemoryMax=100M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --quiet "$SERVICE"
sudo systemctl restart "$SERVICE"
sleep 4
if systemctl is-active --quiet "$SERVICE"; then
  echo "$SERVICE is running. Logs: journalctl -u $SERVICE -f"
  journalctl -u "$SERVICE" -n 2 --no-pager -o cat
else
  echo "$SERVICE did not start. Logs:" >&2
  journalctl -u "$SERVICE" -n 20 --no-pager >&2
  exit 1
fi
