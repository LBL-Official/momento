#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT after 10 (collector healthy for a few minutes). Installs the systemd drop-ins that (a) start the runtime through ncaab.injuries.runtime_main (listing overlay on
# availability fingerprint + p_play for M5/M6/M7, M2 via fingerprint) and (b) serve /api/injuries/* from the API. Restarts the two units (one command at a time, owner approval).
# Rollback: 98_disable_overlay.sh (removes the drop-ins; back to the participation-only behaviour).
source "$(dirname "$0")/common.sh"; need_root
D=$(dirname "$0")
sudo -u $USER_NAME env PYTHONPATH=$PYPATH NCAAB_INJURY_DB=$INJ_DB $BASE/venv/bin/python -c "
from ncaab.injuries import runtime_main as R; ok=R.install(); print('overlay install check:', ok, R.STATE['error']); raise SystemExit(0 if ok else 1)" || { echo "overlay targets missing in this code release: NOT enabling"; exit 1; }
for s in runtime api; do
  install -d /etc/systemd/system/momento-ncaab-machine-$s.service.d
  install -m 0644 $D/dropins/$s-injuries.conf /etc/systemd/system/momento-ncaab-machine-$s.service.d/injuries.conf
done
systemctl daemon-reload
for u in momento-ncaab-machine-runtime momento-ncaab-machine-api; do systemctl is-enabled --quiet $u && systemctl restart $u && say "restarted $u" || say "$u not enabled: drop-in installed, start it with ../04_start.sh"; done
sleep 30; "$D/health_check_injuries.sh" || true
