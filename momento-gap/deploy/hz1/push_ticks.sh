#!/usr/bin/env bash
# Push the raw order-book downloads (export_ticks.py output) to hz-1, resumable: NCAAB first (small), then the NBA tick parquet. Re-run until it exits 0.
set -euo pipefail
HOST="${HZ1_HOST:-root@116.203.95.242}"; KEY="${HZ1_KEY:-$HOME/.ssh/momento_hetzner}"
SRC="$HOME/MomentoArchive/gap/ticks"
ssh -i "$KEY" "$HOST" 'mkdir -p /var/www/pace-spread-ticks/ncaab /var/www/pace-spread-ticks/nba'
for sub in ncaab nba; do
  rsync -a --partial --inplace --append-verify -e "ssh -i $KEY -o ConnectTimeout=20 -o ServerAliveInterval=30 -o Compression=no" "$SRC/$sub/" "$HOST:/var/www/pace-spread-ticks/$sub/"
done
echo "ticks pushed"
