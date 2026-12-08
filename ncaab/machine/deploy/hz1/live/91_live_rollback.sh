#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Rolls the live feed back WITHOUT touching pregame data: stops/disables the poller, removes the drop-ins, restarts runtime + API (they return to the reconstructed
# daily plays). Poller data in live_obs is KEPT (append-only record; --purge deletes it). To also revert the code: bash ../90_rollback_code.sh.
source "$(dirname "$0")/../common.sh"; need_root
systemctl disable --now momento-ncaab-live-poller 2>/dev/null || true
rm -f /etc/systemd/system/momento-ncaab-machine-runtime.service.d/live.conf /etc/systemd/system/momento-ncaab-machine-api.service.d/live.conf
rmdir /etc/systemd/system/momento-ncaab-machine-runtime.service.d /etc/systemd/system/momento-ncaab-machine-api.service.d 2>/dev/null || true
rm -f /etc/systemd/system/momento-ncaab-live-poller.service
systemctl daemon-reload
for u in momento-ncaab-machine-runtime momento-ncaab-machine-api; do systemctl is-active --quiet $u && { systemctl restart $u; say "restarted $u"; }; done
[ "${1:-}" = "--purge" ] && rm -rf $DATA/live_obs && say "live_obs purged"
say "rolled back (live_obs kept unless --purge)"
