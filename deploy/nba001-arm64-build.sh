#!/usr/bin/env bash
# Build and verify the NBA Bot 001 worker on a throwaway ARM64 Amazon Linux host.
# Do not cross-compile from macOS.
# NBA001_PRODUCTION=0 (default): production submission is compiled out and the build fails otherwise.
# NBA001_PRODUCTION=1: builds with --features production-orders. That binary can only send real
# orders when the runtime authorization file, bound to this exact binary/policy/config/contract,
# and every live gate allow it; with no such file it behaves exactly like shadow.
set -euo pipefail

ROOT="${1:-.}"
OUT_DIR="${2:-/tmp/nba001}"
BUILD_ID="${3:-$(date -u +%Y%m%dT%H%M%SZ)}"
cd "$ROOT"

test "$(uname -m)" = aarch64
test -f apps/nba-001/Cargo.toml
test -f config/nba-001.toml
test -f research/vital/bots/nba-001/strategy/execution_contract.json

PROD="${NBA001_PRODUCTION:-0}"
FEATURES=()
if [[ "$PROD" == 1 ]]; then FEATURES=(--features production-orders); fi
grep -q 'pub const PRODUCTION_ORDERS_COMPILED: bool = false;' apps/nba-001/src/venue.rs
grep -q 'const _: () = assert!(!PRODUCTION_ORDERS_COMPILED);' apps/nba-001/src/venue.rs
cargo test -p momento-strategy-nba
cargo test -p momento-nba-001 "${FEATURES[@]}"
# long release suites (incident tape replay, chaos soaks): never #[ignore]d out of a release
cargo test --release -p momento-nba-001 "${FEATURES[@]}" -- --ignored incident_replay_tests first79_pipeline_soak soak_long
cargo test -p momento-kalshi --test production_auth production_observe_is_get_only
# Whole-program optimization for this binary only (measured -8% on the order path; no change to
# arithmetic, durability or panic behaviour). Not applied to the workspace profile.
CARGO_PROFILE_RELEASE_LTO=fat CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1 \
  NBA001_GIT_SHA="${NBA001_GIT_SHA:-UNAVAILABLE}" NBA001_BUILD_ID="$BUILD_ID" cargo build --release -p momento-nba-001 "${FEATURES[@]}"

BIN=target/release/momento-nba-001
file "$BIN" | grep -q "ARM aarch64"
"$BIN" --version | grep -q "$BUILD_ID"
if [[ "$PROD" == 1 ]]; then
  "$BIN" --version | grep -q "production_orders_compiled=true"
else
  "$BIN" --version | grep -q "production_orders_compiled=false"
fi
mkdir -p "$OUT_DIR"
if [[ "$PROD" == 1 ]]; then echo true > "$OUT_DIR/PRODUCTION_BUILD"; else echo false > "$OUT_DIR/PRODUCTION_BUILD"; fi
cp -a "$BIN" "$OUT_DIR/momento-nba-001"
cp -a config/nba-001.toml "$OUT_DIR/nba-001.toml"
cp -a research/vital/bots/nba-001/strategy/execution_contract.json "$OUT_DIR/execution_contract.json"
cp -a research/vital/bots/nba-001/strategy/execution_contract_v1.json "$OUT_DIR/execution_contract_v1.json"
cp -a research/vital/bots/nba-001/strategy/nba_teams_v1.json "$OUT_DIR/nba_teams_v1.json"
cp -a research/vital/bots/nba-001/strategy/espn_mappings.json "$OUT_DIR/espn_mappings.json"
cp -a config/nba-001-first78-live-v1.toml.example "$OUT_DIR/nba-001-first78-live-v1.toml"
cp -a deploy/momento-nba-001.service deploy/nba001-fetch-secret.sh deploy/nba001-atomic-deploy.sh deploy/nba001-migrate-and-deploy.sh deploy/nba001-deploy-guard.py "$OUT_DIR/"
(cd "$OUT_DIR" && sha256sum PRODUCTION_BUILD momento-nba-001 nba-001.toml execution_contract.json execution_contract_v1.json nba-001-first78-live-v1.toml momento-nba-001.service nba001-fetch-secret.sh nba001-atomic-deploy.sh nba001-migrate-and-deploy.sh nba001-deploy-guard.py | tee SHA256)
echo "BUILD_OK build_id=$BUILD_ID"
