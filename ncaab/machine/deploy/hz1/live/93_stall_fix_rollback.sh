#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Removes the stall-fix drop-ins (watchdog, caps, finished dir, poller archive). Restarts nothing; the code release is rolled back with ../90_rollback_code.sh.
source "$(dirname "$0")/../common.sh"; need_root
D=/etc/systemd/system
rm -f $D/momento-ncaab-machine-runtime.service.d/watchdog.conf $D/momento-ncaab-machine-runtime.service.d/live_finished.conf $D/momento-ncaab-machine-api.service.d/live_finished.conf $D/momento-ncaab-live-poller.service.d/archive.conf
systemctl daemon-reload
say "drop-ins removed (live_obs_finished and its files are kept). Restart the units to apply."
