#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT (optional, once). Backfills the RotoWire-CBB Bluesky feed to 2026-11-01 (publish-time receipt proxy, flagged backfill=1; about 6 pages, polite 0.6 s gap).
# The 4 Wayback Covers snapshots are NOT shipped here (calibration already contains them); live Covers history starts at the first collector poll.
source "$(dirname "$0")/common.sh"; need_root
sudo -u $USER_NAME env PYTHONPATH=$BASE/current $BASE/venv/bin/python -m ncaab.injuries.run backfill-bsky --db $INJ_DB
sudo -u $USER_NAME env PYTHONPATH=$BASE/current $BASE/venv/bin/python -m ncaab.injuries.run status --db $INJ_DB | head -30
