#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT AFTER 03 AND AFTER THE MAC AGENTS ARE STOPPED (one writer per data dir). Starts runtime, API, export timer.
source "$(dirname "$0")/common.sh"; need_root
systemctl enable --now momento-ncaab-machine-runtime.service; sleep 20
systemctl is-active momento-ncaab-machine-runtime.service
systemctl enable --now momento-ncaab-machine-api.service; sleep 5
systemctl enable --now momento-ncaab-site-export.timer
"$(dirname "$0")/health_check.sh"
