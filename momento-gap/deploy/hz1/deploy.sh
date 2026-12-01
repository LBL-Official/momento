#!/usr/bin/env bash
# Deploy the StrykeMachine pace-spread site to momento-hz-1 (idempotent). Run from momento-gap/:  bash deploy/hz1/deploy.sh
#   1. builds dist/full (page + both leagues' packs)   2. rsyncs it to /var/www/pace-spread   3. installs the nginx conf (only if changed), opens tcp/8082 (ufw),
#   4. nginx -t, then a graceful reload (never a restart)   5. verifies from the Mac through the public port.
# Touches nothing else on the host: no other nginx conf, no service of the bot / STRYKE / MACHINE.
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
SSH=(ssh -i "$KEY" -o ConnectTimeout=20 "$HOST")
cd "$HERE"
uv run --python 3.12 --with numpy --with pandas --with pyarrow --with pyyaml python build.py full
"${SSH[@]}" 'mkdir -p /var/www/pace-spread'
rsync -az --delete -e "ssh -i $KEY -o ConnectTimeout=20" dist/full/ "$HOST:/var/www/pace-spread/"
"${SSH[@]}" 'mkdir -p /var/www/pace-spread-ticks'
[ -f "$HOME/MomentoArchive/gap/ticks/README.txt" ] && rsync -az -e "ssh -i $KEY -o ConnectTimeout=20" "$HOME/MomentoArchive/gap/ticks/README.txt" "$HOST:/var/www/pace-spread-ticks/"
# the raw order-book files are large: push them with deploy/hz1/push_ticks.sh (resumable)
CONF=deploy/hz1/momento-pace-spread.conf
if ! "${SSH[@]}" "cmp -s - /etc/nginx/conf.d/momento-pace-spread.conf" < "$CONF" 2>/dev/null; then
  scp -i "$KEY" -q "$CONF" "$HOST:/etc/nginx/conf.d/momento-pace-spread.conf"; echo "nginx conf installed"
fi
"${SSH[@]}" 'ufw status | grep -q "8082/tcp" || ufw allow 8082/tcp comment "pace-spread origin" >/dev/null; nginx -t 2>&1 && systemctl reload nginx && echo "nginx reloaded"'
IP="${HOST#*@}"
curl -fsS -m 20 "http://$IP:8082/health" && curl -fsS -m 30 -o /dev/null -w "index %{http_code}\n" "http://$IP:8082/" \
  && curl -fsS -m 60 -o /dev/null -w "ncaab pack %{http_code} %{size_download}B (gzip)\n" -H 'Accept-Encoding: gzip' "http://$IP:8082/data/ncaab/pack_private.json" \
  && curl -fsS -m 60 -o /dev/null -w "nba pack %{http_code} %{size_download}B (gzip)\n" -H 'Accept-Encoding: gzip' "http://$IP:8082/data/nba/pack_private.json"
curl -fsS -m 30 -o /dev/null -w "ticks index %{http_code}\n" "http://$IP:8082/ticks/"
echo "pace-spread is live at http://$IP:8082/"
