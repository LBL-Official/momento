#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Removes the overlay drop-ins and restarts runtime + API (participation-only availability again). The collector keeps running.
source "$(dirname "$0")/common.sh"; need_root
for s in runtime api; do rm -f /etc/systemd/system/momento-ncaab-machine-$s.service.d/injuries.conf; rmdir /etc/systemd/system/momento-ncaab-machine-$s.service.d 2>/dev/null || true; done
systemctl daemon-reload
for u in momento-ncaab-machine-runtime momento-ncaab-machine-api; do systemctl is-active --quiet $u && systemctl restart $u && say "restarted $u" || true; done
say "overlay disabled (store and collector untouched)"
