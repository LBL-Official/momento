#!/bin/bash
# Records the SHA-256 of the collector SOURCE tree (the unmodified research/kalshi_archive/collector) into COLLECTOR_SOURCE.sha256.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
COL="$HERE/../kalshi_archive/collector"
( cd "$COL" && shasum -a 256 Cargo.toml Cargo.lock src/*.rs ) > "$HERE/COLLECTOR_SOURCE.sha256"
echo "wrote $HERE/COLLECTOR_SOURCE.sha256 ($(wc -l < "$HERE/COLLECTOR_SOURCE.sha256") files)"
