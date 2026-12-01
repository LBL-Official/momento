#!/usr/bin/env bash
# Update the files of the installed ITM Pace Trade services on hz-1 and restart ONLY momento-itm-nba / momento-itm-ncaab; verify both leagues; roll back the files on failure.
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"; HERE="$(cd "$(dirname "$0")/.." && pwd)"; IP="${HOST#*@}"
cd "$HERE"; bash tools/package.sh >/dev/null 2>&1
SSH=(ssh -i "$KEY" -o ConnectTimeout=20 "$HOST")
"${SSH[@]}" 'rm -rf /opt/momento-itm/app.prev && cp -a /opt/momento-itm/app /opt/momento-itm/app.prev'
scp -i "$KEY" -q dist/momento-itm-pace-trade.tar.gz "$HOST:/tmp/mitm.tgz"
back() { echo "FAILED: restoring previous files"; "${SSH[@]}" 'rm -rf /opt/momento-itm/app && mv /opt/momento-itm/app.prev /opt/momento-itm/app && systemctl restart momento-itm-ncaab momento-itm-nba'; exit 1; }
trap back ERR
"${SSH[@]}" 'rm -rf /opt/momento-itm/app/* && tar -xzf /tmp/mitm.tgz -C /opt/momento-itm/app 2>/dev/null; rm -f /tmp/mitm.tgz; cp /opt/momento-itm/app/portal/index.html /opt/momento-itm/app/portal/logo.png /var/www/itm-pace-trade/; chown -R root:root /opt/momento-itm/app; systemctl restart momento-itm-ncaab momento-itm-nba'
"${SSH[@]}" 'for p in 3762 3772; do ok=0; for i in $(seq 30); do curl -fsS -m 5 http://127.0.0.1:$p/api/state 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"kalshi_age_s\") is not None and d.get(\"espn_age_s\") is not None and not d[\"errors\"] else 1)" && ok=1 && break; sleep 3; done; [ $ok = 1 ] || exit 1; done'
for L in nba ncaab; do curl -fsS -m 20 "http://$IP:8082/itm/$L/api/state" | python3 -c "import json,sys; d=json.load(sys.stdin); print('$L', d['league'], 'games', len(d['games']), 'errors', d['errors'])"; done
"${SSH[@]}" 'rm -rf /opt/momento-itm/app.prev; systemctl is-active momento-itm-nba momento-itm-ncaab | tr "\n" " "; systemctl show momento-itm-nba momento-itm-ncaab -p MemoryCurrent -p NRestarts | tr "\n" " "; echo'
trap - ERR; echo "ITM services updated"
