#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Stops and removes the NCAAB machine units. Data in /var/lib/momento/ncaab/machine and code in /opt/momento/ncaab-machine are KEPT
# (pass --purge to delete them too). /opt/momento/ncaab-src, /opt/momento/ncaab-venv and the STRYKE-NCAAB timers are never touched.
source "$(dirname "$0")/common.sh"; need_root
for u in momento-ncaab-upcoming-export.timer momento-ncaab-upcoming-export.service momento-ncaab-site-export.timer momento-ncaab-site-export.service momento-ncaab-machine-api.service momento-ncaab-machine-runtime.service momento-ncaab-snapshot.timer momento-ncaab-snapshot.service; do
  systemctl disable --now $u 2>/dev/null || true; rm -f /etc/systemd/system/$u; done
systemctl daemon-reload; say "units removed"
if [ "${1:-}" = "--purge" ]; then rm -rf $BASE $DATA; say "purged $BASE and $DATA"; fi
