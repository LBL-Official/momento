#!/bin/bash
# One-shot STRYKE-NCAAB backfill: reference + rosters, per-season raw ingest (resumable), DuckDB loads,
# identities, availability, PIT export. Seasons default to the validation seasons + current; pass seasons as
# arguments to restrict (e.g. `backfill.sh 2024-25 2025-26`). Run ONLY via systemd-run in momento-apps.slice
# with MemoryMax and RuntimeMaxSec (deploy rule), never while momento-ncaab-stryke-{daily,evening} run
# (single DuckDB writer; the store's flock refuses a second writer anyway), e.g.:
#   systemd-run --unit=ncaab-backfill --slice=momento-apps.slice -p MemoryMax=1280M -p MemoryHigh=1000M \
#     -p RuntimeMaxSec=14400 -p Nice=19 -p OOMScoreAdjust=600 -p User=momento \
#     -E HOME=/var/lib/momento/ncaab -E PYTHONPATH=/opt/momento/ncaab-src \
#     -E NCAAB_STRYKE_DATA=/var/lib/momento/ncaab/stryke -E PYTHONDONTWRITEBYTECODE=1 \
#     /opt/momento/ncaab-src/ncaab/deploy/backfill.sh 2024-25 2025-26
# Resumable: the season ingest checkpoints per date; rerunning continues where it stopped.
# Fail fast: any failing step ends the script (and so the transient unit) with a non-zero status. Before
# 2026-11-04 it ran without -e and kept going after a crashed load until RuntimeMaxSec killed it ~3 h later.
set -euo pipefail
trap 'echo "backfill.sh: FAILED (exit $?) at line $LINENO: $BASH_COMMAND" >&2' ERR
if [ "$#" -gt 0 ]; then SEASONS=("$@"); else SEASONS=(2024-25 2025-26 2026-27); fi
PY=/opt/momento/ncaab-venv/bin/python
cd /var/lib/momento/ncaab
step() { echo "backfill.sh: $(date -u +%H:%M:%S) $*"; "$PY" -m ncaab.stryke.cli "$@"; }
step ingest-reference
for season in "${SEASONS[@]}"; do step ingest-season "$season"; done
step load-reference
step ingest-rosters
step load-reference
for season in "${SEASONS[@]}"; do step load "$season"; done
step identities
for season in "${SEASONS[@]}"; do step availability "$season"; done
step export
step status
echo "backfill.sh: $(date -u +%H:%M:%S) done: ${SEASONS[*]}"
