#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT after 05. Starts the poller, then restarts the runtime and API once so they pick up the drop-ins + new code. The runtime keeps its state in sqlite (restart-safe; live state is rebuilt by replay).
source "$(dirname "$0")/../common.sh"; need_root
systemctl enable --now momento-ncaab-live-poller; say "poller started"
for u in momento-ncaab-machine-runtime momento-ncaab-machine-api; do systemctl is-active --quiet $u && { systemctl restart $u; say "restarted $u"; }; done
sleep 8; bash "$(dirname "$0")/07_live_verify.sh"
