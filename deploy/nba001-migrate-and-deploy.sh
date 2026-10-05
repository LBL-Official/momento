#!/usr/bin/env bash
# FIRST79 V2 release: migrate the previous WAL generation (never delete it) and deploy DISARMED.
#
#   nba001-migrate-and-deploy.sh <s3 bundle prefix ending /> <expected sha256 of momento-nba-001>
#
# Order, each step fail-closed:
#   1. download + verify the bundle (same checks as nba001-atomic-deploy.sh)
#   2. deploy guard against the RUNNING service (fresh heartbeat, engine proves FLAT)
#   3. stop the service (the single-writer lease is then free)
#   4. `v1-migrate-wal --dry-run`, then for real: verifies the old hash chain, refuses an open trade
#      or any economic row after the last snapshot, imports sizing epoch / completion ids / loss and
#      fee state / session count into the NEW genesis, moves the old WAL + snapshots + archive +
#      outbox into quarantine-first79-v2-<ts>/ with a MANIFEST, and writes wal_migration.json whose
#      commitment hash is the `previous` of the new chain's first row
#   5. nba001-atomic-deploy.sh installs the binary and config and restarts DISARMED
#      (its guard accepts the fresh migration record as proof of FLAT)
# This script never writes authorization.json and never arms.
set -euo pipefail
BUNDLE="${1:?s3:// prefix holding the nba001 build bundle (ends with /)}"
EXPECTED="${2:?expected sha256 of momento-nba-001}"
REGION="${AWS_DEFAULT_REGION:-us-east-1}"
STATE=/var/lib/momento/nba-001
UNIT=momento-nba-001.service
BIN=/usr/local/bin/momento-nba-001
STAGE=$(mktemp -d /tmp/nba001-mig.XXXXXX)
trap 'rm -rf "$STAGE"' EXIT

aws s3 cp "${BUNDLE}SHA256" "$STAGE/SHA256" --region "$REGION" --only-show-errors
for f in $(awk '{print $2}' "$STAGE/SHA256"); do
  aws s3 cp "${BUNDLE}${f}" "$STAGE/$f" --region "$REGION" --only-show-errors
done
(cd "$STAGE" && sha256sum -c SHA256 --quiet)
test "$(sha256sum "$STAGE/momento-nba-001" | awk '{print $1}')" = "$EXPECTED"
aws s3 cp "${BUNDLE}nba001-atomic-deploy.sh" "$STAGE/atomic.sh" --region "$REGION" --only-show-errors
chmod 0755 "$STAGE/momento-nba-001"

python3 "$STAGE/nba001-deploy-guard.py" "$STATE" >&2 || { echo "DEPLOY_ABORT_LIVE_EXPOSURE: nothing modified" >&2; exit 75; }
OLD_SHA=$(sha256sum "$BIN" | awk '{print $1}')

systemctl stop "$UNIT"
MIGRATED=0
restore_old() {
  if [[ "$MIGRATED" != 1 ]]; then
    echo "migration did not complete; nothing was moved: restarting the previous service" >&2
    systemctl start "$UNIT" || true
  fi
}
trap 'restore_old; rm -rf "$STAGE"' EXIT

ARGS=(v1-migrate-wal --state-dir "$STATE" --contract "$STAGE/execution_contract_v1.json" \
      --old-binary-sha256 "$OLD_SHA" --old-strategy FIRST78_LIVE_V5)
"$STAGE/momento-nba-001" "${ARGS[@]}" --dry-run > "$STAGE/plan.json"
python3 - "$STAGE/plan.json" <<'PY'
import json, sys
p = json.load(open(sys.argv[1]))
r = p["record"]
print("MIGRATION_PLAN old_rows=%s old_terminal=%s epoch=%s equity=%s completions=%s mod10=%s session_filled=%s" % (
    p["old_chain"]["rows"], p["old_chain"]["terminal_hash"][:16], r["imported"]["sizing_epoch_id"],
    r["imported"]["frozen_epoch_equity_cents"], r["imported"]["completion_count"],
    r["imported"]["completion_count_mod_10"], r["imported"]["session_filled_trades"]))
PY
"$STAGE/momento-nba-001" "${ARGS[@]}" > "$STAGE/done.json"
MIGRATED=1
chown momento:momento "$STATE/wal_genesis.json" "$STATE/wal_migration.json" 2>/dev/null || true
cp "$STAGE/done.json" "$STATE/migration_result.json"
MIG_ID=$(python3 -c "import json;print(json.load(open('$STATE/migration_result.json'))['record']['quarantine_dir'])")
echo "MIGRATED quarantine=$MIG_ID"

bash "$STAGE/atomic.sh" "$BUNDLE" "$EXPECTED" first78_live_v1
