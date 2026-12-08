#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Disables the overlay, stops/removes the collector and refit units. The store $INJ_DATA is KEPT (--purge deletes it).
source "$(dirname "$0")/common.sh"; need_root
"$(dirname "$0")/98_disable_overlay.sh" || true
for u in momento-ncaab-injuries-refit.timer momento-ncaab-injuries-refit.service momento-ncaab-injuries-collector.service; do systemctl disable --now $u 2>/dev/null || true; rm -f /etc/systemd/system/$u; done
systemctl daemon-reload; say "units removed"
[ "${1:-}" = "--purge" ] && { rm -rf $INJ_DATA; say "purged $INJ_DATA"; } || true
