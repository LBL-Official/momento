#!/usr/bin/env bash
# Shared settings for the NCAAB SM V1 hz-1 kit. Source it; never run it directly. Every script is idempotent and prints what it changed.
set -euo pipefail
export BASE=/opt/momento/ncaab-machine                 # NEW tree. /opt/momento/ncaab-src and /opt/momento/ncaab-venv (STRYKE-NCAAB daily timers) are never touched
export DATA=/var/lib/momento/ncaab/machine             # runtime data (one writer: the runtime unit)
export SNAP=$DATA/stryke-snapshot                      # read-only snapshot of the STRYKE-NCAAB store, replaced atomically
export LIVE_STORE=/var/lib/momento/ncaab/stryke/db/ncaab_stryke.duckdb   # authoritative store (written by the daily build 14:40 UTC and evening sweeps)
export ARCHIVE=${NCAAB_ARCHIVE_ROOT:-/var/lib/momento/archive-scratch/2026-27}
export EXPORT=$DATA/export/site/v1
export USER_NAME=momento
need_root() { [ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }; }
say() { echo "[$(date -u +%H:%M:%S)] $*"; }
