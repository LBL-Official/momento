#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Points $BASE/current back to the previous release (written by 01_install_code.sh) and restarts the NCAAB machine units if they are active.
source "$(dirname "$0")/common.sh"; need_root
prev=$(cat $BASE/previous 2>/dev/null || true); [ -n "$prev" ] && [ -d "$prev" ] || { echo "no previous release recorded"; exit 1; }
ln -sfn "$prev" $BASE/current.new && mv -T $BASE/current.new $BASE/current; say "current -> $prev"
for u in momento-ncaab-machine-runtime momento-ncaab-machine-api; do systemctl is-active --quiet $u && systemctl restart $u && say "restarted $u" || true; done
