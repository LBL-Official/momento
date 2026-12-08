#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT (owner), AFTER 00_bundle_on_mac.sh + 01_install_code.sh installed the release that contains ncaab_machine/livehealth.py (runtime stall fix, 2026-12-07).
# Installs the drop-ins (runtime watchdog + caps, finished-games dir for runtime / API / poller). Starts / restarts NOTHING. Idempotent. Rollback: 93_stall_fix_rollback.sh.
source "$(dirname "$0")/../common.sh"; need_root
HERE=$(dirname "$0")
test -f $BASE/current/ncaab/machine/backend/ncaab_machine/livehealth.py || { echo "current release has no livehealth.py (not the stall-fix release): run 00_bundle_on_mac.sh + 01_install_code.sh first"; exit 1; }
grep -q "def tail" $BASE/current/ncaab/machine/live_poller/poller.py || { echo "current release poller has no incremental tail (old release)"; exit 1; }
install -d -o $USER_NAME -g $USER_NAME -m 0755 $DATA/live_obs_finished          # may already exist (the supervisor moved 167 finished games there by hand on 2026-12-07)
D=/etc/systemd/system
install -d $D/momento-ncaab-machine-runtime.service.d $D/momento-ncaab-machine-api.service.d $D/momento-ncaab-live-poller.service.d
install -m 0644 $HERE/units/runtime.d/watchdog.conf $HERE/units/runtime.d/live_finished.conf $D/momento-ncaab-machine-runtime.service.d/
install -m 0644 $HERE/units/api.d/live_finished.conf $D/momento-ncaab-machine-api.service.d/
install -m 0644 $HERE/units/poller.d/archive.conf $D/momento-ncaab-live-poller.service.d/
systemctl daemon-reload
say "installed (nothing restarted). Next, off game hours, one at a time: systemctl restart momento-ncaab-machine-runtime ; momento-ncaab-machine-api ; momento-ncaab-live-poller ; then bash $HERE/11_stall_fix_verify.sh"
