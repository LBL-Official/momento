#!/bin/bash
# Builds the UNMODIFIED archive collector into a private target dir (never touches research/kalshi_archive/collector/target).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="${1:-$HOME/MomentoArchive/tennis-runtime/build/target}"
mkdir -p "$TARGET"
CARGO_TARGET_DIR="$TARGET" cargo build --release --offline --manifest-path "$HERE/../kalshi_archive/collector/Cargo.toml"
BIN="$TARGET/release/momento-tape"
shasum -a 256 "$BIN"
echo "binary: $BIN"
