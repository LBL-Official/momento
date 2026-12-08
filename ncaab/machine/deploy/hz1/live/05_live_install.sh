#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT, AFTER 00/01 installed the NEW code release (supervisor/multi/api/live_poller changed). Installs the poller unit and the runtime/API drop-ins. Starts NOTHING. Idempotent.
source "$(dirname "$0")/../common.sh"; need_root
HERE=$(dirname "$0")
test -f $BASE/current/ncaab/machine/live_poller/poller.py || { echo "current release has no live_poller: run 00_bundle_on_mac.sh + 01_install_code.sh first"; exit 1; }
grep -q NCAAB_LIVE_OBS $BASE/current/ncaab/machine/backend/ncaab_machine/supervisor.py || { echo "current release is too old (no NCAAB_LIVE_OBS support)"; exit 1; }
install -d -o $USER_NAME -g $USER_NAME -m 0755 $DATA/live_obs
install -m 0644 $HERE/units/momento-ncaab-live-poller.service /etc/systemd/system/
for u in runtime api; do install -d /etc/systemd/system/momento-ncaab-machine-$u.service.d; install -m 0644 $HERE/units/$u.d/live.conf /etc/systemd/system/momento-ncaab-machine-$u.service.d/live.conf; done
systemctl daemon-reload
sudo -u $USER_NAME env PYTHONPATH=$BASE/current:$BASE/current/ncaab/machine/backend:$BASE/current/ncaab/machine $BASE/venv/bin/python -c "from live_poller import poller; print('import ok, ESPN base', poller.BASE)"
say "installed (not started). Next: 06_live_start.sh"
