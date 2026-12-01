#!/usr/bin/env bash
# Remove everything install.sh created on hz-1. Safe to run at any point and repeatedly.
set -uo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
ssh -i "$KEY" -o ConnectTimeout=20 "$HOST" '
systemctl disable --now momento-pace-live.service 2>/dev/null; rm -f /etc/systemd/system/momento-pace-live.service; systemctl daemon-reload
rm -f /etc/nginx/pace-live.d/live.conf; nginx -t 2>&1 && systemctl reload nginx
rm -rf /opt/momento-pace-live; id pacelive >/dev/null 2>&1 && userdel pacelive
echo "rolled back: unit, nginx route, files and user removed"'
