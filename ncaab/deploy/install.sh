#!/bin/bash
# Install / update STRYKE-NCAAB on momento-hz-1 (run as root, from the synced code at /opt/momento/ncaab-src).
#   code   /opt/momento/ncaab-src        (rsync of the repo's ncaab/ package)
#   venv   /opt/momento/ncaab-venv       (uv, pinned deploy/requirements.txt, system python3.14)
#   data   /var/lib/momento/ncaab/stryke (owner momento)
#   units  momento-ncaab-stryke-daily.{service,timer}, momento-ncaab-stryke-evening.{service,timer}
# Touches nothing else: no capture, NBA STRYKE/MACHINE, featurestore, scraper or replay unit.
set -euo pipefail
SRC=/opt/momento/ncaab-src
VENV=/opt/momento/ncaab-venv
UV=/opt/momento/uv/bin/uv
export UV_CACHE_DIR=/opt/momento/uv/cache
if [ ! -x "$VENV/bin/python" ]; then
  "$UV" venv --python /usr/bin/python3.14 "$VENV"
fi
"$UV" pip install --python "$VENV/bin/python" -q -r "$SRC/ncaab/deploy/requirements.txt"
install -d -o momento -g momento -m 0750 /var/lib/momento/ncaab /var/lib/momento/ncaab/stryke
chmod -R a+rX "$SRC"
for u in momento-ncaab-stryke-daily momento-ncaab-stryke-evening; do
  install -m 0644 "$SRC/ncaab/deploy/$u.service" /etc/systemd/system/
  install -m 0644 "$SRC/ncaab/deploy/$u.timer" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now momento-ncaab-stryke-daily.timer momento-ncaab-stryke-evening.timer
systemctl list-timers --no-pager momento-ncaab-stryke-daily.timer momento-ncaab-stryke-evening.timer
