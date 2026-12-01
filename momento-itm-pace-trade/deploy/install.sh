#!/usr/bin/env bash
# Install ITM Pace Trade (read-only NBA + NCAAB desks) on momento-hz-1. Run from momento-itm-pace-trade/ on the Mac:  bash deploy/install.sh
# One change at a time, each checked; any failure runs rollback.sh and leaves the host as it was. Touches NOTHING else (no capture service, no bot, no other nginx conf, not momento-pace-live).
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"; SSH=(ssh -i "$KEY" -o ConnectTimeout=20 "$HOST"); IP="${HOST#*@}"
cd "$HERE"
rollback() { if [ "${ITM_KEEP:-0}" = 1 ]; then echo "FAILED (ITM_KEEP=1: not rolling back)"; exit 1; fi; echo "FAILED: rolling back"; bash "$HERE/deploy/rollback.sh" || true; exit 1; }
trap rollback ERR
echo "== 0. pre-check (load / RAM)"; "${SSH[@]}" 'L=$(cut -d" " -f1 /proc/loadavg); A=$(awk "/MemAvailable/ {print int(\$2/1024)}" /proc/meminfo); echo "load $L, available ${A} MB"; awk -v l="$L" "BEGIN{exit !(l<4.5)}" && [ "$A" -gt 800 ]'
echo "== 1. package"; bash tools/package.sh
echo "== 2. user + files"; "${SSH[@]}" 'id itmpace >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin itmpace; mkdir -p /opt/momento-itm/app /var/www/itm-pace-trade'
scp -i "$KEY" -q dist/momento-itm-pace-trade.tar.gz "$HOST:/tmp/momento-itm-pace-trade.tar.gz"
"${SSH[@]}" 'rm -rf /opt/momento-itm/app/* && tar -xzf /tmp/momento-itm-pace-trade.tar.gz -C /opt/momento-itm/app 2>/dev/null; rm -f /tmp/momento-itm-pace-trade.tar.gz; cp /opt/momento-itm/app/portal/index.html /opt/momento-itm/app/portal/logo.png /var/www/itm-pace-trade/'
echo "== 3. venv"; "${SSH[@]}" 'python3 -m venv /opt/momento-itm/venv && /opt/momento-itm/venv/bin/pip install -q --no-cache-dir -r /opt/momento-itm/app/requirements.txt && /opt/momento-itm/venv/bin/pip freeze > /opt/momento-itm/pip-freeze.txt; chown -R root:root /opt/momento-itm; chmod -R go-w /opt/momento-itm'
echo "== 4. systemd units (ncaab first: the NBA desk does not depend on it)"
for L in ncaab nba; do scp -i "$KEY" -q deploy/momento-itm-$L.service "$HOST:/etc/systemd/system/momento-itm-$L.service"; done
"${SSH[@]}" 'systemctl daemon-reload && systemctl enable --now momento-itm-ncaab.service && systemctl enable --now momento-itm-nba.service'
echo "   waiting for live Kalshi + ESPN data on 127.0.0.1:3762 / 3772"
"${SSH[@]}" 'for p in 3762 3772; do ok=0; for i in $(seq 40); do curl -fsS -m 5 http://127.0.0.1:$p/api/state 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"kalshi_age_s\") is not None and d.get(\"espn_age_s\") is not None and not d[\"errors\"] else 1)" && ok=1 && break; sleep 3; done; [ $ok = 1 ] || exit 1; done'
echo "== 5. nginx route (own snippet in /etc/nginx/pace-live.d, included by the 8082 server)"
"${SSH[@]}" 'test -d /etc/nginx/pace-live.d'; scp -i "$KEY" -q deploy/itm.locations.conf "$HOST:/etc/nginx/pace-live.d/itm.conf"
"${SSH[@]}" 'nginx -t 2>&1 && systemctl reload nginx'
echo "== 6. verify through the public port"
curl -fsS -m 20 -o /dev/null -w "portal %{http_code}\n" "http://$IP:8082/itm/"
for L in nba ncaab; do curl -fsS -m 20 "http://$IP:8082/itm/$L/api/state" | python3 -c "import json,sys; d=json.load(sys.stdin); print('$L', d['league'], 'games', len(d['games']), 'kalshi_age', round(d['kalshi_age_s'],1), 'espn_age', round(d['espn_age_s'],1), 'errors', d['errors'], d['mode'])"; done
curl -fsS -m 30 "http://$IP:8082/itm/ncaab/engine/api/state" | python3 -c "import json,sys; d=json.load(sys.stdin); print('engine games', len(d['games']), 'kalshi_age', round(d['kalshi_age'],1))"
curl -sS -m 20 -o /dev/null -w "order route (expect 404) %{http_code}\n" "http://$IP:8082/itm/nba/api/order/status"
"${SSH[@]}" 'systemctl is-active momento-itm-nba momento-itm-ncaab; systemctl show momento-itm-nba momento-itm-ncaab -p MemoryCurrent -p CPUUsageNSec -p NRestarts | tr "\n" " "; echo; uptime | sed "s/.*load/load/"'
trap - ERR; echo "ITM Pace Trade installed: http://$IP:8082/itm/"
