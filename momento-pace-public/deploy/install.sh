#!/usr/bin/env bash
# Install the read-only live dashboard on momento-hz-1 (idempotent). Run from momento-pace-public/ on the Mac:  bash deploy/install.sh
# One change at a time, each checked; any failure runs rollback.sh and leaves the host as it was. Touches NOTHING else (no capture service, no bot, no other nginx conf).
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"; SSH=(ssh -i "$KEY" -o ConnectTimeout=20 "$HOST"); IP="${HOST#*@}"
cd "$HERE"
rollback() { echo "FAILED: rolling back"; bash "$HERE/deploy/rollback.sh" || true; exit 1; }
trap rollback ERR
echo "== 0. pre-check (load / RAM)"; "${SSH[@]}" 'L=$(cut -d" " -f1 /proc/loadavg); A=$(awk "/MemAvailable/ {print int(\$2/1024)}" /proc/meminfo); echo "load $L, available ${A} MB"; awk -v l="$L" "BEGIN{exit !(l<4.5)}" && [ "$A" -gt 800 ]'
echo "== 1. package"; bash tools/package.sh
echo "== 2. user + files"; "${SSH[@]}" 'id pacelive >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin pacelive; mkdir -p /opt/momento-pace-live/app'
scp -i "$KEY" -q dist/momento-pace-public.tar.gz "$HOST:/tmp/momento-pace-public.tar.gz"
"${SSH[@]}" 'rm -rf /opt/momento-pace-live/app/* && tar -xzf /tmp/momento-pace-public.tar.gz -C /opt/momento-pace-live/app && rm -f /tmp/momento-pace-public.tar.gz'
echo "== 3. venv (python3 -m venv + pip install -r requirements.txt)"
"${SSH[@]}" 'python3 -m venv /opt/momento-pace-live/venv && /opt/momento-pace-live/venv/bin/pip install -q --no-cache-dir -r /opt/momento-pace-live/app/requirements.txt && /opt/momento-pace-live/venv/bin/pip freeze > /opt/momento-pace-live/pip-freeze.txt; chown -R root:root /opt/momento-pace-live; chmod -R go-w /opt/momento-pace-live'
echo "== 4. systemd unit"; scp -i "$KEY" -q deploy/momento-pace-live.service "$HOST:/etc/systemd/system/momento-pace-live.service"
"${SSH[@]}" 'systemctl daemon-reload && systemctl enable --now momento-pace-live.service'
echo "   waiting for live Kalshi + ESPN data on 127.0.0.1:3752"
"${SSH[@]}" 'for i in $(seq 40); do curl -fsS -m 5 http://127.0.0.1:3752/api/state 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"games\") and d[\"errors\"][\"kalshi\"] is None and d[\"errors\"][\"espn\"] is None else 1)" && exit 0; sleep 3; done; exit 1'
echo "== 5. nginx route (own snippet under /etc/nginx/pace-live.d, included by the 8082 server)"
"${SSH[@]}" 'mkdir -p /etc/nginx/pace-live.d'; scp -i "$KEY" -q deploy/pace-live.locations.conf "$HOST:/etc/nginx/pace-live.d/live.conf"
scp -i "$KEY" -q "$HERE/../momento-gap/deploy/hz1/momento-pace-spread.conf" "$HOST:/etc/nginx/conf.d/momento-pace-spread.conf"   # the 8082 server conf that carries the zone + include line
"${SSH[@]}" 'nginx -t 2>&1 && systemctl reload nginx'
echo "== 6. verify through the public port"
curl -fsS -m 20 "http://$IP:8082/live/api/state" | python3 -c "import json,sys; d=json.load(sys.stdin); print('games', len(d['games']), 'kalshi_age', round(d['kalshi_age'],1), 'espn_age', round(d['espn_age'],1), 'errors', d['errors'])"
curl -sS -m 20 -o /dev/null -w "page %{http_code}\n" "http://$IP:8082/live/"
curl -sS -m 20 -o /dev/null -w "order route (expect 404) %{http_code}\n" "http://$IP:8082/live/api/order/status"
"${SSH[@]}" 'systemctl is-active momento-pace-live; systemctl show momento-pace-live -p MemoryCurrent -p CPUUsageNSec -p NRestarts; uptime | sed "s/.*load/load/"'
trap - ERR; echo "live dashboard installed: http://$IP:8082/live/"
