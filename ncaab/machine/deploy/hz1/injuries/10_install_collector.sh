#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT after ../01_install_code.sh (the bundle must contain ncaab/injuries). Creates the store dir, installs the collector + refit units, seeds
# the ESPN roster cache (3 min, 0.5 s gap), starts the collector. Idempotent. Does not touch the runtime or API.
source "$(dirname "$0")/common.sh"; need_root
D=$(dirname "$0")
install -d -o $USER_NAME -g $USER_NAME -m 0755 $INJ_DATA $INJ_DATA/calibration
sudo -u $USER_NAME env PYTHONPATH=$BASE/current $BASE/venv/bin/python -c "import ncaab.injuries.run, ncaab.injuries.overlay, ncaab.injuries.api_router" || { echo "bundle lacks ncaab/injuries or a dependency"; exit 1; }
for u in momento-ncaab-injuries-collector.service momento-ncaab-injuries-refit.service momento-ncaab-injuries-refit.timer; do install -m 0644 $D/units/$u /etc/systemd/system/; done
systemctl daemon-reload
if [ ! -s $INJ_DB ] || [ "$(sudo -u $USER_NAME sqlite3 $INJ_DB 'select count(*) from athletes' 2>/dev/null || echo 0)" -lt 4000 ]; then
  say "seeding roster cache (about 3 minutes)"; sudo -u $USER_NAME env PYTHONPATH=$BASE/current $BASE/venv/bin/python -m ncaab.injuries.run roster --db $INJ_DB
fi
systemctl enable --now momento-ncaab-injuries-collector.service; sleep 20
systemctl is-active momento-ncaab-injuries-collector.service
say "collector running. Optional weekly candidate refit: systemctl enable --now momento-ncaab-injuries-refit.timer. Next: 11_backfill.sh (optional), then 12_enable_overlay.sh"
