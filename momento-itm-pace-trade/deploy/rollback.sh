#!/usr/bin/env bash
# Remove everything install.sh created on hz-1 (not momento-pace-live). Safe to run at any point and repeatedly.
set -uo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
ssh -i "$KEY" -o ConnectTimeout=20 "$HOST" '
systemctl disable --now momento-itm-nba.service momento-itm-ncaab.service 2>/dev/null; rm -f /etc/systemd/system/momento-itm-nba.service /etc/systemd/system/momento-itm-ncaab.service; systemctl daemon-reload
rm -f /etc/nginx/pace-live.d/itm.conf; nginx -t 2>&1 && systemctl reload nginx
rm -rf /opt/momento-itm /var/www/itm-pace-trade; id itmpace >/dev/null 2>&1 && userdel itmpace
echo "rolled back: units, nginx route, files and user removed"'
