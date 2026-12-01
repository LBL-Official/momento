#!/usr/bin/env bash
# Update the files of the installed momento-pace-live service on hz-1 and restart ONLY that unit; verify; roll back the files on failure.
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"; HERE="$(cd "$(dirname "$0")/.." && pwd)"; IP="${HOST#*@}"
cd "$HERE"; bash tools/package.sh >/dev/null 2>&1
SSH=(ssh -i "$KEY" -o ConnectTimeout=20 "$HOST")
"${SSH[@]}" 'rm -rf /opt/momento-pace-live/app.prev && cp -a /opt/momento-pace-live/app /opt/momento-pace-live/app.prev'
scp -i "$KEY" -q dist/momento-pace-public.tar.gz "$HOST:/tmp/mpp.tgz"
back() { echo "FAILED: restoring previous files"; "${SSH[@]}" 'rm -rf /opt/momento-pace-live/app && mv /opt/momento-pace-live/app.prev /opt/momento-pace-live/app && systemctl restart momento-pace-live'; exit 1; }
trap back ERR
"${SSH[@]}" 'rm -rf /opt/momento-pace-live/app/* && tar -xzf /tmp/mpp.tgz -C /opt/momento-pace-live/app 2>/dev/null; rm -f /tmp/mpp.tgz; chown -R root:root /opt/momento-pace-live/app; systemctl restart momento-pace-live'
"${SSH[@]}" 'for i in $(seq 30); do curl -fsS -m 5 http://127.0.0.1:3752/api/state 2>/dev/null | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"games\") and d[\"errors\"][\"kalshi\"] is None and d[\"errors\"][\"espn\"] is None else 1)" && exit 0; sleep 3; done; exit 1'
curl -fsS -m 20 "http://$IP:8082/live/api/state" | python3 -c "import json,sys; d=json.load(sys.stdin); print('live games', len(d['games']), 'errors', d['errors'])"
"${SSH[@]}" 'rm -rf /opt/momento-pace-live/app.prev; systemctl is-active momento-pace-live; systemctl show momento-pace-live -p MemoryCurrent -p NRestarts | tr "\n" " "; echo'
trap - ERR; echo "momento-pace-live updated"
