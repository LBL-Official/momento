#!/usr/bin/env bash
# hz-1 site export (run by momento-ncaab-site-export.service as momento). Order: shadow daily (freeze, outcomes, report) -> replay export for the last 2 finished ET days
# -> coverage. comparison.json / matrix.json / component_status.json are copied from the release bundle's docs (static evidence; regenerate with tools/backfill_models.py
# + tools/model_compare_report.py, a manual / weekly job). Kalshi in replay files: only games with a mapped quote file are filled (see README_HZ1.md, limitation).
set -euo pipefail
BASE=/opt/momento/ncaab-machine; PY=$BASE/venv/bin/python; B=$BASE/current/ncaab/machine/backend
DATA=/var/lib/momento/ncaab/machine; EXPORT=$DATA/export/site/v1; mkdir -p "$EXPORT"
$PY -m ncaab_machine.shadow daily
D1=$(date -u -d 'yesterday' +%F); D2=$(date -u -d '2 days ago' +%F)
$PY $B/tools/replay_batch.py --store "$NCAAB_STRYKE_DATA" --dates "$D1" "$D2" --out "$EXPORT" --pred-dir "$DATA/predictions_export"
mkdir -p "$EXPORT/_cov"; $PY $B/tools/checkpoint_coverage.py --store "$NCAAB_STRYKE_DATA" --seasons 2026-27 --out-dir "$EXPORT/_cov"
mv -f "$EXPORT/_cov/SM_V1_CHECKPOINT_COVERAGE.json" "$EXPORT/coverage.json"; rm -rf "$EXPORT/_cov"
echo "export ok: $(ls "$EXPORT/games" | wc -l) game files"
