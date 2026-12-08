#!/usr/bin/env bash
# RUN ON THE MAC. Builds a code bundle of ncaab/ (no .venv, no caches) and prints the scp command. Nothing is sent by this script.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)            # .../Momento
OUT=${1:-/tmp/ncaab-machine-bundle}; mkdir -p "$OUT"
TAR="$OUT/ncaab-machine-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
tar -C "$REPO" --exclude='ncaab/.venv' --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache' --exclude='ncaab/machine/backend/tools/__pycache__' -czf "$TAR" ncaab
shasum -a 256 "$TAR" | tee "$TAR.sha256"
echo "scp -i ~/.ssh/momento_hetzner '$TAR' '$TAR.sha256' root@116.203.95.242:/root/ncaab-machine-bundles/   # mkdir -p /root/ncaab-machine-bundles first"
