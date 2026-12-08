#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT AFTER 01 and 02. Installs the runtime unit and the API unit (does NOT start anything the Mac agents also write: see README handover).
source "$(dirname "$0")/common.sh"; need_root
for u in momento-ncaab-machine-runtime.service momento-ncaab-machine-api.service momento-ncaab-site-export.service momento-ncaab-site-export.timer momento-ncaab-upcoming-export.service momento-ncaab-upcoming-export.timer; do
  install -m 0644 "$(dirname "$0")/units/$u" /etc/systemd/system/; done
chmod +x $BASE/current/ncaab/machine/deploy/hz1/site_export.sh
systemctl daemon-reload
say "units installed. Start order: systemctl enable --now momento-ncaab-machine-runtime  (then)  momento-ncaab-machine-api  (then)  momento-ncaab-site-export.timer"
